"""Tests for all Hus entity platforms."""

from datetime import datetime, timedelta
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hus.const import (
    ACTIVITY_TYPES,
    PLATFORMS,
    ROUTINE_EVENT_TYPES,
)
from custom_components.hus.models import HusSseEvent
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util

from .conftest import (
    API,
    BEDTIME_DONE,
    BEDTIME_RUNNING,
    BEDTIME_STUCK,
    FULL_INFO,
    HOUSE_CLOSED,
    HOUSE_DISCONNECTED,
    HOUSE_PAYLOAD,
    INFO_PAYLOAD,
    INSTANCE_ID,
    LAST_RUN,
    LEAVING,
    WASHER,
    advance,
    check,
    get_state,
    house,
    lock,
    make_entry,
    mock_standard_endpoints,
    opening,
    refresh,
    requests,
    routine,
    routines,
    setup_entry,
    silent,
)

SOMETHING_OPEN = "binary_sensor.hus_something_open"
LOCKS = "binary_sensor.hus_locks"
STUCK = "binary_sensor.hus_routine_stuck"
BEDTIME = "sensor.hus_ins_bett_gehen"
START_BEDTIME = "button.hus_start_ins_bett_gehen"
RETRY = "button.hus_retry_what_is_stuck"

pytestmark = pytest.mark.usefixtures("disable_sse")


async def press(hass: HomeAssistant, entity_id: str) -> None:
    """Press a button."""
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, target={ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def test_sensors_come_first() -> None:
    """Test sensors know the new values when a binary sensor starts an automation."""
    assert PLATFORMS.index(Platform.SENSOR) < PLATFORMS.index(Platform.BINARY_SENSOR)


@pytest.mark.parametrize(
    ("payload", "state", "names"),
    [
        (HOUSE_CLOSED, STATE_OFF, ([], [], [])),
        (HOUSE_PAYLOAD, STATE_ON, (["Garagentor"], ["Fenster Ida"], ["Fenster Bad"])),
        (house(opening("Fenster Ida", "gekippt")), STATE_ON, ([], ["Fenster Ida"], [])),
        # Nobody knows about a gate that only listens, and it is named for that
        (house(uncertain=(silent("Hoftor", "tor"),)), STATE_UNKNOWN, ([], [], ["Hoftor"])),
        # The bolt is out, but the door stands open, and somebody has hidden its contact
        ({**HOUSE_CLOSED, "abgeschlossen": False}, STATE_ON, ([], [], [])),
        (house(locks=(lock("Garagentür", "offen"),)), STATE_OFF, ([], [], [])),
        # Nothing is known to be open, but that is not the same as closed
        (
            house(not_reporting=(silent("Fenster Bad", "fenster"), silent("Decke Garage"))),
            STATE_UNKNOWN,
            ([], [], ["Fenster Bad"]),
        ),
        # What was open before the connection broke says nothing about now
        (
            {**HOUSE_PAYLOAD, "stand": "getrennt", "alles_zu": None, "abgeschlossen": None},
            STATE_UNKNOWN,
            ([], [], []),
        ),
        ({**HOUSE_CLOSED, "stand": "getrennt"}, STATE_UNKNOWN, ([], [], [])),
    ],
)
async def test_something_open(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    payload: dict[str, Any],
    state: str,
    names: tuple[list[str], ...],
) -> None:
    """Test the sensor only says closed if Hus is sure, and names what is not."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=payload)
    sensor = get_state(hass, SOMETHING_OPEN)
    assert sensor.state == state
    assert sensor.attributes["device_class"] == "opening"
    assert tuple(sensor.attributes[key] for key in ("open", "tilted", "not_reporting")) == names


@pytest.mark.parametrize(
    ("locks", "state", "unlocked", "not_reporting"),
    [
        ((lock("Garagentür"),), STATE_OFF, [], []),
        ((lock("Garagentür", "offen"), lock("Haustür")), STATE_ON, ["Garagentür"], []),
        ((lock("Garagentür", None), lock("Haustür")), STATE_UNKNOWN, [], ["Garagentür"]),
        (
            (lock("Garagentür", "offen"), lock("Haustür", None)),
            STATE_ON,
            ["Garagentür"],
            ["Haustür"],
        ),
    ],
)
async def test_locks(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    locks: tuple[dict[str, Any], ...],
    state: str,
    unlocked: list[str],
    not_reporting: list[str],
) -> None:
    """Test the lock sensor is on while something is not locked."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=house(locks=locks))
    sensor = get_state(hass, LOCKS)
    assert sensor.state == state
    assert sensor.attributes["device_class"] == "lock"
    assert sensor.attributes["unlocked"] == unlocked
    assert sensor.attributes["not_reporting"] == not_reporting


async def test_locks_come_and_go(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test there is no sensor for locks in a house without locks."""
    without = house(locks=())
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=without)
    assert hass.states.get(LOCKS) is None

    await refresh(hass, aioclient_mock, mock_config_entry)
    assert get_state(hass, LOCKS).state == STATE_ON
    entity_registry.async_update_entity(LOCKS, name="Türschlösser")

    # Hus forgets them while it is not connected, which is no reason to remove anything
    away = {**HOUSE_DISCONNECTED, "schloesser": []}
    await refresh(hass, aioclient_mock, mock_config_entry, haus=away)
    assert get_state(hass, LOCKS).state == STATE_UNKNOWN
    await refresh(hass, aioclient_mock, mock_config_entry)
    assert get_state(hass, LOCKS).attributes[ATTR_FRIENDLY_NAME] == "Hus Türschlösser"

    await refresh(hass, aioclient_mock, mock_config_entry, haus=without)
    assert hass.states.get(LOCKS) is None
    assert entity_registry.async_get(LOCKS) is None


async def test_something_stuck(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test the sensor names the routines and what did not work in them."""
    leaving = routine(
        "aus-dem-haus",
        "Aus dem Haus",
        "haengt",
        punkte=[check("Lichter aus", "haengt", "Esstisch", "Decke Garage")],
    )
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_STUCK, leaving)
    )
    sensor = get_state(hass, STUCK)
    assert sensor.state == STATE_ON
    assert sensor.attributes["device_class"] == "problem"
    assert sensor.attributes["routines"] == ["Ins Bett gehen", "Aus dem Haus"]
    assert sensor.attributes["stuck"] == ["Garagentor zu", "Lichter aus (Esstisch, Decke Garage)"]

    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE))
    sensor = get_state(hass, STUCK)
    assert sensor.state == STATE_OFF
    assert sensor.attributes["routines"] == sensor.attributes["stuck"] == []


async def test_counters(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test numbers, the names behind them, and that zero is not made up."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)

    def _check(key: str, value: str, names: str, expected: list[str] | None) -> None:
        sensor = get_state(hass, f"sensor.hus_{key}")
        assert sensor.state == value, key
        assert sensor.attributes.get(names) == expected

    _check("open_doors_and_windows", "2", "openings", ["Garagentor", "Fenster Ida"])
    _check("lights_on", "2", "lights", ["Esstisch", "Decke Flur"])
    _check("devices_not_reporting", "2", "devices", ["Decke Garage", "Fenster Bad"])

    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_CLOSED)
    _check("open_doors_and_windows", "0", "openings", [])

    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_DISCONNECTED)
    _check("open_doors_and_windows", STATE_UNKNOWN, "openings", None)
    _check("lights_on", STATE_UNKNOWN, "lights", None)
    _check("devices_not_reporting", STATE_UNKNOWN, "devices", None)


async def test_attributes_stay_small(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test long lists do not end up in the state machine."""
    many = [opening(f"Fenster {number}", "gekippt") for number in range(1, 40)]
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=house(*many))
    assert len(get_state(hass, SOMETHING_OPEN).attributes["tilted"]) == 10
    for entity in ("sensor.hus_open_doors_and_windows", "sensor.hus_tilted_windows"):
        sensor = get_state(hass, entity)
        assert sensor.state == "39"
        assert len(sensor.attributes["openings"]) == 10
        assert sensor.state_info is not None
        assert "openings" in sensor.state_info["unrecorded_attributes"]


@pytest.mark.parametrize(
    ("payload", "state", "attributes"),
    [
        (
            BEDTIME_STUCK,
            "stuck",
            {
                "stuck": ["Garagentor zu"],
                "waiting": 1,
                "started_at": datetime(2026, 12, 22, 21, 41, 7, tzinfo=dt_util.UTC),
                "started_by": "Anna",
                "last_result": "done",
                "last_started_at": datetime(2026, 12, 21, 20, 55, 40, tzinfo=dt_util.UTC),
                "last_stuck": [],
                "routine_id": "gute-nacht",
            },
        ),
        (BEDTIME_RUNNING, "running", {"stuck": [], "waiting": 2}),
        (BEDTIME_DONE, "done", {"stuck": [], "waiting": 0}),
        (
            routine(
                "gute-nacht",
                "Ins Bett gehen",
                zuletzt={**LAST_RUN, "stand": "haengt", "haengt": ["Garagentor zu"]},
            ),
            "idle",
            {
                "stuck": [],
                "started_at": None,
                "started_by": None,
                "last_result": "stuck",
                "last_stuck": ["Garagentor zu"],
            },
        ),
        (
            routine("gute-nacht", "Ins Bett gehen"),
            "idle",
            {"last_result": None, "last_started_at": None, "last_stuck": []},
        ),
        # A state from the future is no reason to fail
        (routine("gute-nacht", "Ins Bett gehen", "pausiert"), STATE_UNKNOWN, {"waiting": 0}),
    ],
)
async def test_routine_sensor(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    payload: dict[str, Any],
    state: str,
    attributes: dict[str, Any],
) -> None:
    """Test every routine has a sensor that says how it is going."""
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, info=FULL_INFO, ablaeufe=routines(payload)
    )
    sensor = get_state(hass, BEDTIME)
    assert sensor.state == state
    assert sensor.attributes[ATTR_FRIENDLY_NAME] == "Hus Ins Bett gehen"
    assert sensor.attributes["options"] == ["idle", "running", "stuck", "done"]
    assert {key: sensor.attributes[key] for key in attributes} == attributes
    assert sensor.state_info is not None
    assert {"started_by", "stuck", "last_stuck"} <= sensor.state_info["unrecorded_attributes"]


async def test_routines_come_and_go(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test entities follow the routines while Home Assistant runs."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE))
    assert hass.states.get("sensor.hus_aus_dem_haus") is None

    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE, LEAVING))
    assert get_state(hass, "sensor.hus_aus_dem_haus").state == "idle"
    assert get_state(hass, "button.hus_start_aus_dem_haus").state == STATE_UNKNOWN

    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(LEAVING))
    for entity_id in (BEDTIME, START_BEDTIME):
        assert hass.states.get(entity_id) is None
        assert entity_registry.async_get(entity_id) is None
    # All the others are still there
    assert get_state(hass, "sensor.hus_aus_dem_haus").state == "idle"
    assert get_state(hass, "sensor.hus_lights_on").state == "2"
    assert entity_registry.async_get(RETRY) is not None

    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE, LEAVING))
    assert get_state(hass, BEDTIME).state == "done"


async def test_routines_that_were_deleted_while_home_assistant_was_off(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test leftovers are removed, but only once Hus is connected."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    entity_registry.async_update_entity(BEDTIME, name="Schlafen")
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)

    # Both have just started, and Hus is waiting for Home Assistant
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, haus=HOUSE_DISCONNECTED, ablaeufe=routines())
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(BEDTIME) is not None
    assert entity_registry.async_get("sensor.hus_aus_dem_haus") is not None

    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE))
    sensor = get_state(hass, BEDTIME)
    assert sensor.state == "done"
    assert sensor.attributes[ATTR_FRIENDLY_NAME] == "Hus Schlafen"
    assert entity_registry.async_get("sensor.hus_aus_dem_haus") is None


async def test_routines_that_are_missing_while_hus_is_not_connected(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test entities are not removed on the word of a Hus that is starting."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    await refresh(
        hass, aioclient_mock, mock_config_entry, haus=HOUSE_DISCONNECTED, ablaeufe=routines()
    )
    for entity_id in (BEDTIME, START_BEDTIME, RETRY):
        assert get_state(hass, entity_id).state == STATE_UNAVAILABLE
    await refresh(hass, aioclient_mock, mock_config_entry)
    assert get_state(hass, BEDTIME).state == "stuck"
    assert get_state(hass, START_BEDTIME).state == STATE_UNKNOWN


async def test_no_button_for_a_routine_that_asks_for_face_id(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test there is nothing to press that Hus refuses anyway."""

    def answer(only_in_hus: bool | None) -> dict[str, Any]:
        return routines(BEDTIME_DONE, {**LEAVING, "nur_in_hus": only_in_hus})

    # While Hus is starting, it does not know yet what the script has to do with
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, haus=HOUSE_DISCONNECTED, ablaeufe=answer(None)
    )
    button = "button.hus_start_aus_dem_haus"
    assert entity_registry.async_get(button) is None
    for only_in_hus, exists in ((True, False), (False, True), (None, True), (True, False)):
        await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=answer(only_in_hus))
        assert (entity_registry.async_get(button) is not None) is exists
        assert (hass.states.get(button) is not None) is exists
    # Somebody may start it in Hus, so the sensor stays
    assert get_state(hass, "sensor.hus_aus_dem_haus").state == "idle"


async def test_buttons_with_an_older_hus(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test every routine has a button if Hus does not say which one asks for Face ID."""
    older = {key: value for key, value in LEAVING.items() if key != "nur_in_hus"}
    await setup_entry(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(older))
    assert get_state(hass, "button.hus_start_aus_dem_haus").state == STATE_UNKNOWN


async def test_renamed_routine(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test entities take over a new name and keep their ID."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    renamed = {**BEDTIME_STUCK, "name": "Schlafen gehen"}
    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(renamed, LEAVING))
    assert get_state(hass, BEDTIME).attributes[ATTR_FRIENDLY_NAME] == "Hus Schlafen gehen"
    button = get_state(hass, START_BEDTIME)
    assert button.attributes[ATTR_FRIENDLY_NAME] == "Hus Start Schlafen gehen"
    entry = entity_registry.async_get(START_BEDTIME)
    assert entry is not None
    assert entry.original_name == "Start Schlafen gehen"


async def test_disabled_by_default(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test which entities have to be enabled first, and that all IDs are stable."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    entries = er.async_entries_for_config_entry(entity_registry, mock_config_entry.entry_id)
    disabled = {entry.unique_id for entry in entries if entry.disabled_by is not None}
    assert disabled == {
        f"{INSTANCE_ID}_home_assistant_connected",
        f"{INSTANCE_ID}_sse_connected",
    }
    assert {
        (entry.domain, entry.unique_id.removeprefix(f"{INSTANCE_ID}_")) for entry in entries
    } == {
        ("binary_sensor", "something_open"),
        ("binary_sensor", "locks"),
        ("binary_sensor", "house_ready_to_leave"),
        ("binary_sensor", "house_state_uncertain"),
        ("binary_sensor", "something_stuck"),
        ("binary_sensor", "home_assistant_connected"),
        ("binary_sensor", "sse_connected"),
        ("button", "retry_stuck"),
        ("button", "start_routine_gute-nacht"),
        ("button", "start_routine_aus-dem-haus"),
        ("event", "activity"),
        ("event", "routine"),
        ("sensor", "open"),
        ("sensor", "lights_on"),
        ("sensor", "not_reporting"),
        ("sensor", "tilted_windows"),
        ("sensor", "open_exterior_doors"),
        ("sensor", "open_gates"),
        ("sensor", "unlocked_locks"),
        ("sensor", "longest_opening_duration"),
        ("sensor", "running_machines"),
        ("sensor", "running_routines"),
        ("sensor", "routine_gute-nacht"),
        ("sensor", "routine_aus-dem-haus"),
    }


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_connections(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test the two connections are told apart."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    home_assistant = "binary_sensor.hus_connection_to_home_assistant"
    live = "binary_sensor.hus_live_connection"
    assert get_state(hass, home_assistant).state == STATE_ON
    assert get_state(hass, live).state == STATE_OFF

    mock_config_entry.runtime_data._set_sse_state(True)
    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_DISCONNECTED)
    assert get_state(hass, home_assistant).state == STATE_OFF
    assert get_state(hass, live).state == STATE_ON


async def test_unavailable_without_hus(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test entities say so when Hus is gone, and come back."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=HOUSE_CLOSED)
    entity_ids = [
        SOMETHING_OPEN,
        LOCKS,
        STUCK,
        BEDTIME,
        START_BEDTIME,
        RETRY,
        "binary_sensor.hus_house_ready_to_leave",
    ]
    uncertainty = "binary_sensor.hus_house_state_uncertain"
    assert get_state(hass, uncertainty).state == STATE_OFF

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/info", exc=aiohttp.ClientError("down"))
    await mock_config_entry.runtime_data.async_refresh()
    assert {get_state(hass, entity_id).state for entity_id in entity_ids} == {STATE_UNAVAILABLE}
    assert get_state(hass, uncertainty).state == STATE_ON

    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_CLOSED)
    assert STATE_UNAVAILABLE not in {get_state(hass, entity_id).state for entity_id in entity_ids}
    assert get_state(hass, uncertainty).state == STATE_OFF


def test_every_kind_in_the_log_is_known() -> None:
    """Test the event entity leaves out nothing that the contract of the API names."""
    assert set(ACTIVITY_TYPES) == {
        *("aufgeschlossen", "abgeschlossen", "geoeffnet", "geschlossen", "angehalten"),
        *("eingeschaltet", "ausgeschaltet", "ablauf", "face_id"),
    }


@pytest.mark.parametrize(
    ("event_type", "field", "entity_id", "types"),
    [
        ("protokoll", "art", "event.hus_activity", ACTIVITY_TYPES),
        ("ablauf", "stand", "event.hus_routine", ROUTINE_EVENT_TYPES),
    ],
)
async def test_event_entities(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    event_type: str,
    field: str,
    entity_id: str,
    types: dict[str, str],
) -> None:
    """Test every kind ends up on its entity with a type to trigger on."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, info=FULL_INFO)
    coordinator = mock_config_entry.runtime_data
    assert get_state(hass, entity_id).state == STATE_UNKNOWN
    # Anything else would be a lie, and worse than nothing for a lock
    coordinator._handle_sse_event(HusSseEvent(event_type, {field: "umgebaut"}))
    coordinator._handle_sse_event(HusSseEvent(event_type, {"id": 1}))
    assert get_state(hass, entity_id).state == STATE_UNKNOWN

    for value, expected in types.items():
        coordinator._handle_sse_event(HusSseEvent(event_type, {field: value, "wer": "Ben"}))
        state = get_state(hass, entity_id)
        assert state.attributes["event_type"] == expected
        assert state.attributes["wer"] == "Ben"
    assert get_state(hass, entity_id).attributes["event_types"] == list(types.values())
    others = {"event.hus_activity", "event.hus_routine"} - {entity_id}
    assert {get_state(hass, other).state for other in others} == {STATE_UNKNOWN}
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_start_button(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test a routine starts, and its sensor shows that right away."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE))
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, ablaeufe=routines(BEDTIME_RUNNING))
    aioclient_mock.post(f"{API}/ablaeufe/gute-nacht/starten", json={"ablauf": BEDTIME_RUNNING})
    await press(hass, START_BEDTIME)
    assert requests(aioclient_mock, "POST", "/ablaeufe/gute-nacht/starten") == [{}]
    assert get_state(hass, BEDTIME).state == "running"


async def test_retry_button(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test everything that is stuck is tried again, and only while something is."""
    leaving = {**LEAVING, "stand": "haengt"}
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_STUCK, leaving)
    )
    assert get_state(hass, RETRY).state == STATE_UNKNOWN

    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, ablaeufe=routines(BEDTIME_DONE, LEAVING))
    # The first one has worked in the meantime, which is no reason to give up
    aioclient_mock.post(
        f"{API}/ablaeufe/gute-nacht/nachholen", status=409, json={"fehler": "Hier hängt nichts."}
    )
    aioclient_mock.post(
        f"{API}/ablaeufe/aus-dem-haus/nachholen", json={"versucht": [], "ablauf": LEAVING}
    )
    await press(hass, RETRY)
    for routine_id in ("gute-nacht", "aus-dem-haus"):
        assert requests(aioclient_mock, "POST", f"/ablaeufe/{routine_id}/nachholen") == [{}]
    assert get_state(hass, RETRY).state == STATE_UNAVAILABLE


@pytest.mark.parametrize(
    ("answer", "expected", "tried", "still_stuck"),
    [
        (
            {"status": 403, "json": {"fehler": "Das geht nur in Hus selbst, mit Face ID."}},
            "Das geht nur in Hus selbst, mit Face ID.",
            [{}],
            ["Ins Bett gehen"],
        ),
        ({"status": 502, "json": {"fehler": "Abgelehnt."}}, "Abgelehnt.", [{}], ["Ins Bett gehen"]),
        # No need to wait for Hus once more
        ({"exc": TimeoutError()}, "Hus does not answer", [], ["Ins Bett gehen", "Aus dem Haus"]),
    ],
)
async def test_retry_button_goes_on_after_a_refusal(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    answer: dict[str, Any],
    expected: str,
    tried: list[Any],
    still_stuck: list[str],
) -> None:
    """Test a routine that needs Face ID keeps no other one from being tried again."""
    leaving = {**LEAVING, "stand": "haengt"}
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_STUCK, leaving)
    )
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, ablaeufe=routines(BEDTIME_STUCK, LEAVING))
    aioclient_mock.post(f"{API}/ablaeufe/gute-nacht/nachholen", **answer)
    aioclient_mock.post(
        f"{API}/ablaeufe/aus-dem-haus/nachholen",
        json={"versucht": ["Garagentor"], "ablauf": LEAVING},
    )
    with pytest.raises(HomeAssistantError, match=expected):
        await press(hass, RETRY)
    assert requests(aioclient_mock, "POST", "/ablaeufe/aus-dem-haus/nachholen") == tried
    # What has worked shows right away, although the action has failed
    assert get_state(hass, STUCK).attributes["routines"] == still_stuck


@pytest.mark.parametrize(
    "payloads",
    [
        {"haus": HOUSE_DISCONNECTED},
        {
            "info": {
                **INFO_PAYLOAD,
                "funktionen": {**INFO_PAYLOAD["funktionen"], "schalten": False},
            }
        },
    ],
)
async def test_buttons_that_would_not_work(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    payloads: dict[str, Any],
) -> None:
    """Test there is nothing to press while Hus cannot switch anything."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, **payloads)
    assert get_state(hass, BEDTIME).state == "stuck"
    for entity_id in (START_BEDTIME, RETRY):
        assert get_state(hass, entity_id).state == STATE_UNAVAILABLE


async def test_a_key_that_may_only_read(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Read-only is a deliberate choice. Do not offer actions or suggest a repair."""
    read_only = {**INFO_PAYLOAD, "bereich": "lesen"}
    await setup_entry(hass, aioclient_mock, mock_config_entry, info=read_only)
    assert get_state(hass, BEDTIME).state == "stuck"
    for entity_id in (START_BEDTIME, RETRY):
        assert get_state(hass, entity_id).state == STATE_UNAVAILABLE
    assert not issue_registry.issues
    await refresh(hass, aioclient_mock, mock_config_entry)
    assert get_state(hass, START_BEDTIME).state != STATE_UNAVAILABLE


@pytest.mark.parametrize(
    ("answer", "expected", "key"),
    [
        # Not every refusal has to do with the key
        (
            {"status": 403, "json": {"fehler": "Das geht nur mit Face ID."}},
            ServiceValidationError,
            "api_error",
        ),
        ({"status": 404, "json": {"fehler": "Weg"}}, ServiceValidationError, "api_error"),
        ({"status": 503, "json": {"fehler": "Startet"}}, HomeAssistantError, "api_error"),
        ({"status": 401, "json": {"fehler": "x"}}, HomeAssistantError, "invalid_auth"),
        ({"exc": aiohttp.ClientError("down")}, HomeAssistantError, "cannot_connect"),
    ],
)
async def test_errors_are_translated(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    answer: dict[str, Any],
    expected: type[HomeAssistantError],
    key: str,
) -> None:
    """Test nobody believes a routine has started when it has not."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    aioclient_mock.post(f"{API}/ablaeufe/gute-nacht/starten", **answer)
    with pytest.raises(expected) as err:
        await press(hass, START_BEDTIME)
    assert type(err.value) is expected
    assert err.value.translation_key == key
    if key == "api_error":
        assert answer["json"]["fehler"] in str(err.value)
    assert not issue_registry.issues


async def test_german_names(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test the entities are named in the language of Home Assistant."""
    await hass.config.async_update(language="de")
    await setup_entry(hass, aioclient_mock, make_entry())
    names = {state.attributes[ATTR_FRIENDLY_NAME] for state in hass.states.async_all()}
    assert names >= {
        "Hus Etwas offen",
        "Hus Schlösser",
        "Hus Ablauf hängt",
        "Hus Offene Türen und Fenster",
        "Hus Lichter an",
        "Hus Geräte ohne Meldung",
        "Hus Ins Bett gehen",
        "Hus Ins Bett gehen starten",
        "Hus Hängendes nachholen",
        "Hus Protokoll",
        "Hus Ablauf",
    }


async def test_machine_finish(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    entry = mock_config_entry
    legacy = {key: value for key, value in HOUSE_CLOSED.items() if key != "maschinen"}
    await setup_entry(hass, aioclient_mock, entry, haus=legacy)
    assert entry.runtime_data.data.house.maschinen == []

    async def update(*machines: dict[str, Any]) -> None:
        await refresh(hass, aioclient_mock, entry, haus={**HOUSE_CLOSED, "maschinen": machines})

    await update(WASHER)
    entity = "sensor.hus_willi_finish_time"
    state = get_state(hass, entity)
    assert state.state == "2030-01-02T13:45:00+00:00"
    assert state.attributes["device_class"] == "timestamp"
    assert state.attributes["approximate"] is True
    assert state.attributes["running"] is True
    assert state.attributes["room"] == "Keller"
    assert state.attributes["machine_id"] == "washer-1"
    assert state.attributes["kind"] == "waschmaschine"
    for running in (False, None, True):
        await update({**WASHER, "name": "Wanda", "laeuft": running, "fertig_um": None})
        state = get_state(hass, entity)
        assert state.state == STATE_UNKNOWN
        assert state.attributes["running"] is running
        assert "Wanda" in state.name
    await refresh(hass, aioclient_mock, entry, haus=HOUSE_DISCONNECTED)
    assert get_state(hass, entity).state == STATE_UNAVAILABLE
    await update()
    assert hass.states.get(entity) is None


async def test_house_summary_counts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    payload = house(
        opening("Dachfenster", "gekippt"),
        opening("Terrassentür", kind="terrasse"),
        opening("Haustür", kind="tuer"),
        opening("Hoftor", kind="tor"),
        locks=(lock("Haustür", "offen"),),
        maschinen=[{**WASHER, "fertig_um": None}],
    )
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, haus=payload, ablaeufe=routines(BEDTIME_RUNNING)
    )

    def count(key: str) -> str:
        return get_state(hass, f"sensor.hus_{key}").state

    assert count("tilted_windows") == "1"
    assert count("open_exterior_doors") == "2"
    assert count("open_gates") == "1"
    assert count("unlocked_locks") == "1"
    assert count("running_machines") == "1"
    assert count("running_routines") == "1"

    await refresh(
        hass,
        aioclient_mock,
        mock_config_entry,
        haus=house(
            locks=(lock("Haustür", None),),
            not_reporting=(silent("Hoftor", "tor"),),
            maschinen=[{**WASHER, "laeuft": None}],
        ),
        ablaeufe=routines(routine("gute-nacht", "Ins Bett gehen", stand="new")),
    )
    assert count("tilted_windows") == "0"
    assert count("open_gates") == STATE_UNKNOWN
    assert count("unlocked_locks") == STATE_UNKNOWN
    assert count("running_machines") == STATE_UNKNOWN
    assert count("running_routines") == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("payload", "ready", "uncertain"),
    [
        (house(locks=()), STATE_ON, STATE_OFF),
        (HOUSE_DISCONNECTED, STATE_UNKNOWN, STATE_ON),
        (house(uncertain=(silent("Hoftor", "tor"),)), STATE_UNKNOWN, STATE_ON),
        (house(uncertain=(silent("Haustür", "schloss"),)), STATE_UNKNOWN, STATE_ON),
        (house(locks=(lock("Haustür", "zu", "offen"),)), STATE_OFF, STATE_OFF),
        (house(locks=(lock("Haustür", "zu", "unbekannt"),)), STATE_UNKNOWN, STATE_ON),
        (
            house(opening("Dachfenster", "gekippt"), locks=(lock("Haustür", None),)),
            STATE_OFF,
            STATE_ON,
        ),
    ],
)
async def test_departure_safety(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    payload: dict[str, Any],
    ready: str,
    uncertain: str,
) -> None:
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=payload)
    assert get_state(hass, "binary_sensor.hus_house_ready_to_leave").state == ready
    assert get_state(hass, "binary_sensor.hus_house_state_uncertain").state == uncertain


async def test_longest_opening_duration(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2026-12-22T14:40:00Z")
    window = opening("Dachfenster", "gekippt")
    door = {**opening("Terrassentür", kind="terrasse"), "seit": "2026-12-22T14:37:00Z"}
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=house(window, door))
    entity = "sensor.hus_longest_opening_duration"
    assert get_state(hass, entity).state == "8"
    aioclient_mock.clear_requests()
    # Use the long SSE backstop interval so only the local timer is due.
    mock_config_entry.runtime_data._set_sse_state(True)
    await advance(hass, freezer, timedelta(minutes=1))
    assert get_state(hass, entity).state == "9"
    assert not aioclient_mock.mock_calls

    for bad_time in (
        None,
        "invalid",
        "2026-02-31T14:37:00Z",
        "2026-12-22T14:37:00",
        "2030-01-02T13:45:00Z",
    ):
        await refresh(
            hass, aioclient_mock, mock_config_entry, haus=house(window, {**door, "seit": bad_time})
        )
        assert get_state(hass, entity).state == STATE_UNKNOWN
    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_CLOSED)
    assert get_state(hass, entity).state == "0"


async def test_machine_running_entity(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    entry = mock_config_entry
    machine = {**WASHER, "fertig_um": None}
    await setup_entry(hass, aioclient_mock, entry, haus=house(maschinen=[machine]))
    entity = "binary_sensor.hus_willi_running"
    assert get_state(hass, entity).state == STATE_ON

    for running, state in ((False, STATE_OFF), (None, STATE_UNKNOWN)):
        machine = {**machine, "name": "Wanda", "laeuft": running}
        await refresh(hass, aioclient_mock, entry, haus=house(maschinen=[machine]))
        assert get_state(hass, entity).state == state
        assert "Wanda" in get_state(hass, entity).name

    await refresh(hass, aioclient_mock, entry, haus=HOUSE_DISCONNECTED)
    assert get_state(hass, entity).state == STATE_UNAVAILABLE
    await refresh(hass, aioclient_mock, entry, haus=HOUSE_CLOSED)
    assert hass.states.get(entity) is None


async def test_private_events_and_revoked_permissions(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Require explicit grants, including for servers without individual permissions."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    log = "event.hus_activity"
    for kind in ("face_id", "aufgeschlossen"):
        coordinator._handle_sse_event(HusSseEvent("protokoll", {"art": kind, "wer": "Anna"}))
        assert get_state(hass, log).state == STATE_UNKNOWN
    assert get_state(hass, BEDTIME).attributes["started_by"] is None
    await refresh(hass, aioclient_mock, mock_config_entry, info=FULL_INFO)
    coordinator._handle_sse_event(
        HusSseEvent("protokoll", {"art": "aufgeschlossen", "wer": "Anna", "geraet": {"id": "a"}})
    )
    state = get_state(hass, log)
    assert state.attributes["wer"] == "Anna"
    assert state.state_info is not None
    assert {"wer", "geraet", "text", "haengt"} <= state.state_info["unrecorded_attributes"]
    await refresh(
        hass,
        aioclient_mock,
        mock_config_entry,
        info={**FULL_INFO, "freigaben": {"lesen": True, "sicherheit": True}},
    )
    assert get_state(hass, log).attributes["wer"] is None
    await refresh(
        hass, aioclient_mock, mock_config_entry, info={**FULL_INFO, "freigaben": {"lesen": False}}
    )
    assert "geraet" not in get_state(hass, log).attributes
    assert get_state(hass, BEDTIME).state == STATE_UNAVAILABLE
