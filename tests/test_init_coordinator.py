"""Tests for integration setup, unload, coordinator, SSE push, and repairs."""

import asyncio
from collections.abc import AsyncIterator, Callable, Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_capture_events
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hus.api import HusAuthError, HusConnectionError, HusForbiddenError
from custom_components.hus.const import (
    CONF_POLLING_INTERVAL,
    CONF_SLUG,
    DOMAIN,
    EVENT_HUS,
    POLLING_WHEN_SSE_CONNECTED,
)
from custom_components.hus.coordinator import HusPart
from custom_components.hus.models import HusSseEvent
from custom_components.hus.repairs import (
    auth_issue_id,
    disconnected_issue_id,
    unreachable_issue_id,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from .conftest import (
    API,
    BASE_URL,
    BEDTIME_DONE,
    FULL_INFO,
    HOUSE_CLOSED,
    HOUSE_DISCONNECTED,
    INFO_PAYLOAD,
    INSTANCE_ID,
    OTHER_INFO,
    OTHER_URL,
    advance,
    get_state,
    make_entry,
    make_other_entry,
    mock_standard_endpoints,
    refresh,
    requests,
    routines,
    setup_entry,
)

STREAM = "custom_components.hus.api.HusApiClient.async_stream_events"
ACTIVITY: dict[str, Any] = {
    "id": 812,
    "art": "aufgeschlossen",
    "geraet": {"id": "lock.garagentuer", "name": "Garagentür"},
    "text": "Garagentür aufgeschlossen",
    "wer": "Anna",
    "am": "2026-12-22T16:03:12.000Z",
}
STUCK: dict[str, Any] = {
    "id": "gute-nacht",
    "name": "Ins Bett gehen",
    "stand": "haengt",
    "haengt": [{"text": "Garagentor zu", "geraete": ["Garagentor"], "stumm": False}],
    "wer": "Anna",
    "gestartet_am": "2026-12-22T21:41:07.000Z",
}

type FakeStream = Callable[..., AsyncIterator[HusSseEvent]]


@pytest.fixture(autouse=True)
def fast_reconnect() -> Generator[None]:
    """Do not wait for real between two attempts."""
    with (
        patch("custom_components.hus.coordinator.SSE_RECONNECT_BASE_DELAY", 0.01),
        patch("custom_components.hus.coordinator.SSE_REFRESH_COOLDOWN", 0.01),
    ):
        yield


@pytest.mark.usefixtures("disable_sse")
async def test_setup_device_and_unload(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test one service device per instance, which follows updates of Hus."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED

    [device] = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
    assert device.identifiers == {(DOMAIN, INSTANCE_ID)}
    assert device.name == "Hus"
    assert device.sw_version == "0.2.0"
    assert device.entry_type is dr.DeviceEntryType.SERVICE

    info = {**INFO_PAYLOAD, "version": "0.3.0", "haushalt_name": "Musterhaus"}
    await refresh(hass, aioclient_mock, mock_config_entry, info=info)
    [device] = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
    assert device.sw_version == "0.3.0"
    assert device.name == "Hus (Musterhaus)"

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert not hass.config_entries.async_loaded_entries(DOMAIN)


@pytest.mark.usefixtures("disable_sse")
@pytest.mark.parametrize(
    ("link", "path", "slug", "expected"),
    [
        ("https://hus.example.net/", "/app/local_hus", "local_hus", "https://hus.example.net"),
        (None, "/app/abc_hus", "local_hus", "homeassistant://app/abc_hus"),
        (None, None, "local_hus", "homeassistant://app/local_hus"),
        (None, None, None, BASE_URL),
        ("kaputt", "/", None, BASE_URL),
        # Without its public address, Hus names itself like this
        ("http://localhost:3200", None, None, BASE_URL),
        ("http://127.0.0.1:3200", None, None, BASE_URL),
        ("http://[::1]:3200", "/app/abc_hus", None, "homeassistant://app/abc_hus"),
    ],
)
async def test_configuration_url(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    aioclient_mock: AiohttpClientMocker,
    link: str | None,
    path: str | None,
    slug: str | None,
    expected: str,
) -> None:
    """Test the device opens Hus in the way that works best."""
    entry = make_entry(data={CONF_SLUG: slug} if slug else {})
    info = {**INFO_PAYLOAD, "link": link, "ha_pfad": path}
    await setup_entry(hass, aioclient_mock, entry, info=info)
    [device] = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    assert device.configuration_url == expected


async def test_rejected_key_creates_repair(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test a rejected key asks for a new one, and removing the entry cleans up."""
    mock_config_entry.add_to_hass(hass)
    aioclient_mock.get(f"{API}/info", status=401, json={"fehler": "Nein"})

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    issue = issue_registry.async_get_issue(DOMAIN, auth_issue_id(mock_config_entry.entry_id))
    assert issue is not None
    assert issue.translation_key == "auth_failed"
    assert issue.translation_placeholders == {"name": "Hus", "url": BASE_URL}
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH

    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    assert not issue_registry.issues


@pytest.mark.parametrize(
    ("answer", "key"),
    [
        ({"exc": aiohttp.ClientError("down")}, "cannot_connect"),
        # A proxy may refuse access for reasons that have nothing to do with the key
        ({"status": 403, "text": "Forbidden"}, "api_error"),
    ],
)
async def test_setup_is_retried(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    answer: dict[str, Any],
    key: str,
) -> None:
    """Test setup waits for a Hus that is not up yet."""
    mock_config_entry.add_to_hass(hass)
    aioclient_mock.get(f"{API}/info", **answer)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_config_entry.error_reason_translation_key == key
    assert not hass.config_entries.flow.async_progress()


@pytest.mark.usefixtures("disable_sse")
@pytest.mark.parametrize(
    "answer", [{"exc": aiohttp.ClientError("down")}, {"status": 500, "json": {"fehler": "Oje"}}]
)
async def test_unreachable_repair_threshold_and_recovery(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    answer: dict[str, Any],
) -> None:
    """Test three failures in a row create a repair, and success removes it."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    issue_id = unreachable_issue_id(mock_config_entry.entry_id)

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/haus", **answer)
    mock_standard_endpoints(aioclient_mock)
    for failures in range(1, 4):
        assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
        await coordinator.async_refresh()
        assert coordinator.consecutive_failures == failures
        assert coordinator.last_update_success is False
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    await refresh(hass, aioclient_mock, mock_config_entry)
    assert coordinator.last_update_success is True
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.usefixtures("disable_sse")
async def test_polling_without_live_connection(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """Test the option decides how often Hus is asked."""
    entry = make_entry(options={CONF_POLLING_INTERVAL: 20})
    await setup_entry(hass, aioclient_mock, entry)
    assert len(requests(aioclient_mock, "GET", "/haus")) == 1
    await advance(hass, freezer, 21)
    assert len(requests(aioclient_mock, "GET", "/haus")) == 2


@pytest.mark.usefixtures("disable_sse")
async def test_partial_refresh(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a part is refreshed on its own, and never stays outdated."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    coordinator._set_sse_state(True)

    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, haus=HOUSE_CLOSED)
    await coordinator.async_refresh_parts(HusPart.HOUSE)
    assert coordinator.data.house.everything_closed is True
    assert [call[1].path for call in aioclient_mock.mock_calls] == ["/api/v1/haus"]

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/haus", exc=aiohttp.ClientError("down"))
    mock_standard_endpoints(aioclient_mock)
    await coordinator.async_refresh_parts(HusPart.HOUSE)
    assert coordinator.last_update_success is False

    # Not only after half an hour, although there is a live connection
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock)
    await advance(hass, freezer, 11)
    assert coordinator.last_update_success is True
    assert coordinator.data.house.everything_closed is False


def stream_of(*events: HusSseEvent, sent: asyncio.Event) -> FakeStream:
    """Return a stream that sends some events and stays open."""

    async def _stream(_self: Any, *, on_connected: Any = None) -> AsyncIterator[HusSseEvent]:
        on_connected()
        for event in events:
            yield event
        sent.set()
        await asyncio.Event().wait()

    return _stream


async def test_sse_push_refreshes_and_fires_events(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test events update the data at once and reach the bus and the event entities."""
    received: list[Event[Any]] = async_capture_events(hass, EVENT_HUS)
    sent = asyncio.Event()
    stream = stream_of(
        HusSseEvent("haus", {}),
        HusSseEvent("ablaeufe", {}),
        HusSseEvent("protokoll", ACTIVITY),
        HusSseEvent("ablauf", STUCK),
        # What a newer Hus may send, and what got lost on the way
        HusSseEvent("protokoll", {**ACTIVITY, "art": "umgebaut"}),
        HusSseEvent("ablauf", {**STUCK, "stand": "abgebrochen"}),
        HusSseEvent("protokoll", {}),
        HusSseEvent("etwas_neues", {"a": 1}),
        sent=sent,
    )
    with patch(STREAM, new=stream):
        await setup_entry(hass, aioclient_mock, mock_config_entry, info=FULL_INFO)
        coordinator = mock_config_entry.runtime_data
        assert sent.is_set()
        assert coordinator.sse_connected is True
        assert coordinator.update_interval == POLLING_WHEN_SSE_CONNECTED

        # Keep people and device details out of recorded bus events
        extra = {"entry_id": mock_config_entry.entry_id, "instance_id": INSTANCE_ID}
        assert [event.data for event in received] == [
            {"id": 812, "art": "aufgeschlossen", **extra, "event_type": "protokoll"},
            {"id": "gute-nacht", "stand": "haengt", **extra, "event_type": "ablauf"},
            {"id": 812, "art": "umgebaut", **extra, "event_type": "protokoll"},
            {"id": "gute-nacht", "stand": "abgebrochen", **extra, "event_type": "ablauf"},
        ]
        # The entities do not make anything up
        activity = get_state(hass, "event.hus_activity")
        assert activity.attributes["event_type"] == "unlocked"
        assert activity.attributes["text"] == "Garagentür aufgeschlossen"
        assert activity.attributes["wer"] == "Anna"
        routine = get_state(hass, "event.hus_routine")
        assert routine.attributes["event_type"] == "stuck"
        assert routine.attributes["haengt"] == STUCK["haengt"]

        # Everything is loaded at setup and after connecting. All the events
        # together lead to one more refresh, which does not ask for the info.
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
        assert len(requests(aioclient_mock, "GET", "/info")) == 2
        for path in ("/haus", "/ablaeufe"):
            assert len(requests(aioclient_mock, "GET", path)) == 3

        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_sse_event_updates_entities(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test a state changes shortly after Hus reported a change."""
    trigger = asyncio.Event()

    async def _stream(_self: Any, *, on_connected: Any = None) -> AsyncIterator[HusSseEvent]:
        on_connected()
        await trigger.wait()
        yield HusSseEvent("haus", {})
        await asyncio.Event().wait()

    with patch(STREAM, new=_stream):
        await setup_entry(hass, aioclient_mock, mock_config_entry)
        assert get_state(hass, "binary_sensor.hus_something_open").state == "on"

        aioclient_mock.clear_requests()
        mock_standard_endpoints(aioclient_mock, haus=HOUSE_CLOSED)
        trigger.set()
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
        assert get_state(hass, "binary_sensor.hus_something_open").state == "off"
        await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_sse_reconnects_and_catches_up(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test interruptions fall back to polling, and every connection reloads all."""
    attempts = 0
    intervals: list[timedelta | None] = []
    connected = asyncio.Event()

    async def _flaky_stream(_self: Any, *, on_connected: Any = None) -> AsyncIterator[HusSseEvent]:
        nonlocal attempts
        attempts += 1
        intervals.append(mock_config_entry.runtime_data.update_interval)
        if attempts == 1:
            raise HusConnectionError("dropped")
        if attempts == 2:
            # A proxy is in the way, that is no reason to ask for a new key
            raise HusForbiddenError("Forbidden", status=403)
        on_connected()
        if attempts == 3:
            # The server closes the connection, like during a restart
            return
        if attempts == 4:
            raise ValueError("line too long")
        connected.set()
        await asyncio.Event().wait()
        yield HusSseEvent("nie", {})

    with patch(STREAM, new=_flaky_stream):
        await setup_entry(hass, aioclient_mock, mock_config_entry)
        await asyncio.wait_for(connected.wait(), timeout=5)
        await hass.async_block_till_done()
        assert attempts == 5
        assert intervals == [timedelta(seconds=60)] * 5
        assert mock_config_entry.runtime_data.sse_connected is True
        assert len(requests(aioclient_mock, "GET", "/info")) == 4
        # Polling worked all the time, so there is nothing to repair
        assert not issue_registry.issues
        await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_backoff_starts_over_after_a_stable_connection(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the delay grows while Hus is away, and only then."""
    delays: list[float] = []
    now = 1000.0
    # Seconds each connection lasts
    durations = iter([0.0, 0.0, 0.0, 120.0, 0.0])
    done = asyncio.Event()

    async def _stream(_self: Any, *, on_connected: Any = None) -> AsyncIterator[HusSseEvent]:
        nonlocal now
        now += next(durations)
        raise HusConnectionError("dropped")
        yield HusSseEvent("nie", {})

    real_sleep = asyncio.sleep

    async def _sleep(delay: float) -> None:
        if delay == 0:
            await real_sleep(0)
            return
        delays.append(delay)
        if len(delays) == 5:
            done.set()
            await asyncio.Event().wait()

    with (
        patch(STREAM, new=_stream),
        patch("custom_components.hus.coordinator.SSE_RECONNECT_BASE_DELAY", 2.0),
        patch("custom_components.hus.coordinator.asyncio.sleep", new=_sleep),
        patch("custom_components.hus.coordinator.monotonic", side_effect=lambda: now),
    ):
        await setup_entry(hass, aioclient_mock, mock_config_entry)
        await done.wait()
    assert delays == [2.0, 4.0, 8.0, 2.0, 4.0]
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_sse_stops_when_the_key_is_rejected(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test a revoked key asks for a new one instead of trying forever."""
    attempts = 0

    async def _rejected(_self: Any, *, on_connected: Any = None) -> AsyncIterator[HusSseEvent]:
        nonlocal attempts
        attempts += 1
        raise HusAuthError("revoked", status=401)
        yield HusSseEvent("nie", {})

    with patch(STREAM, new=_rejected):
        await setup_entry(hass, aioclient_mock, mock_config_entry)
        await asyncio.sleep(0.05)
    assert attempts == 1
    assert issue_registry.async_get_issue(DOMAIN, auth_issue_id(mock_config_entry.entry_id))
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


@pytest.mark.usefixtures("disable_sse")
async def test_hus_without_home_assistant_becomes_a_repair(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a restart is no reason to worry, but ten minutes are."""
    issue_id = disconnected_issue_id(mock_config_entry.entry_id)
    away = {"haus": HOUSE_DISCONNECTED, "ablaeufe": routines()}
    await setup_entry(hass, aioclient_mock, mock_config_entry, **away)
    await advance(hass, freezer, timedelta(minutes=9))
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    # Back in time, so the ten minutes start over
    await refresh(hass, aioclient_mock, mock_config_entry)
    await refresh(hass, aioclient_mock, mock_config_entry, **away)
    await advance(hass, freezer, timedelta(minutes=9))
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
    await advance(hass, freezer, timedelta(minutes=2))
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "home_assistant_disconnected"

    await refresh(hass, aioclient_mock, mock_config_entry)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
    # Nobody waits any longer once the entry is gone
    await refresh(hass, aioclient_mock, mock_config_entry, **away)
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await advance(hass, freezer, timedelta(minutes=11))
    assert not issue_registry.issues


@pytest.mark.usefixtures("disable_sse")
async def test_two_entries_and_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test unloading one Hus leaves the other alone."""
    second = make_other_entry()
    second.add_to_hass(hass)
    mock_standard_endpoints(
        aioclient_mock,
        base_url=OTHER_URL,
        info=OTHER_INFO,
        haus=HOUSE_CLOSED,
        ablaeufe=routines(BEDTIME_DONE),
    )
    first = make_entry()
    await setup_entry(hass, aioclient_mock, first)
    assert second.state is first.state is ConfigEntryState.LOADED
    assert get_state(hass, "binary_sensor.hus_something_open").state == "on"
    assert get_state(hass, "binary_sensor.hus_ferienhaus_something_open").state == "off"
    assert get_state(hass, "sensor.hus_ferienhaus_ins_bett_gehen").state == "done"

    assert await hass.config_entries.async_unload(first.entry_id)
    assert second.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_reload(second.entry_id)
