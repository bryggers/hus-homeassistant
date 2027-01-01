"""Tests for the Hus actions."""

import asyncio
from collections.abc import Iterable
from typing import Any
from unittest.mock import patch

import aiohttp
import probatio as vol
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.hus.api import HusConnectionError, HusNotFoundError
from custom_components.hus.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar

from .conftest import (
    API,
    BEDTIME_DONE,
    BEDTIME_RUNNING,
    BEDTIME_STUCK,
    FULL_INFO,
    HOUSE_CLOSED,
    HOUSE_PAYLOAD,
    LEAVING,
    OTHER_INFO,
    OTHER_URL,
    ROUTINES_PAYLOAD,
    get_state,
    make_entry,
    make_other_entry,
    mock_standard_endpoints,
    requests,
    routine,
    routines,
    setup_entry,
)

START_URL = f"{API}/ablaeufe/gute-nacht/starten"
ROUTINE_URL = f"{API}/ablaeufe/gute-nacht"

pytestmark = pytest.mark.usefixtures("disable_sse")


async def call(hass: HomeAssistant, action: str, **data: Any) -> dict[str, Any]:
    """Call an action and return its response."""
    response = await hass.services.async_call(
        DOMAIN, action, data, blocking=True, return_response=True
    )
    assert response is not None
    return dict(response)


@pytest.fixture
async def entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up Hus."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, info=FULL_INFO)
    aioclient_mock.mock_calls.clear()
    return mock_config_entry


@pytest.mark.usefixtures("entry")
@pytest.mark.parametrize("name", ["gute-nacht", "Ins Bett gehen", " ins BETT gehen! "])
async def test_run_routine(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, name: str
) -> None:
    """Test a routine is found by ID or name, and the action does not wait on its own."""
    aioclient_mock.post(START_URL, json={"ablauf": BEDTIME_RUNNING})
    assert await call(hass, "run_routine", routine=name) == {"ablauf": BEDTIME_RUNNING}
    assert requests(aioclient_mock, "POST", "/ablaeufe/gute-nacht/starten") == [{}]
    assert not requests(aioclient_mock, "GET", "/ablaeufe/gute-nacht")
    # Once to find the name, and once to show that it is running
    assert len(requests(aioclient_mock, "GET", "/ablaeufe")) == 2


def answers(
    aioclient_mock: AiohttpClientMocker, items: Iterable[dict[str, Any] | Exception]
) -> None:
    """Let Hus answer something else about the routine every time it is asked."""
    remaining = iter(items)

    async def _answer(method: str, url: Any, _data: Any) -> AiohttpClientMockResponse:
        item = next(remaining)
        if isinstance(item, Exception):
            raise item
        return AiohttpClientMockResponse(method, url, json={"ablauf": item})

    aioclient_mock.clear_requests()
    aioclient_mock.get(ROUTINE_URL, side_effect=_answer)
    aioclient_mock.post(START_URL, json={"ablauf": BEDTIME_RUNNING})
    mock_standard_endpoints(aioclient_mock, ablaeufe=routines(BEDTIME_DONE))


@pytest.mark.usefixtures("entry")
@pytest.mark.parametrize(
    ("items", "result"),
    [
        ([BEDTIME_RUNNING, BEDTIME_DONE], BEDTIME_DONE),
        # Something is stuck, but the rest is still to come
        (
            [BEDTIME_RUNNING, BEDTIME_STUCK, {**BEDTIME_STUCK, "wartet": 0}],
            {**BEDTIME_STUCK, "wartet": 0},
        ),
        # Nothing is left to wait for, but Hus says it is not over
        ([{**BEDTIME_DONE, "stand": "laeuft"}, BEDTIME_DONE], BEDTIME_DONE),
        # The routine goes on while Hus is away for a moment
        ([BEDTIME_RUNNING, aiohttp.ClientError("restart"), BEDTIME_DONE], BEDTIME_DONE),
    ],
)
async def test_wait_for_the_result(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    items: list[dict[str, Any] | Exception],
    result: dict[str, Any],
) -> None:
    """Test the action comes back once nothing is left to wait for."""
    answers(aioclient_mock, items)
    with patch("custom_components.hus.coordinator.WAIT_INTERVAL_SECONDS", 0.01):
        response = await call(hass, "run_routine", routine="gute-nacht", wait=60)
    assert response == {"ablauf": result}
    assert len(requests(aioclient_mock, "GET", "/ablaeufe/gute-nacht")) == len(items)
    assert get_state(hass, "sensor.hus_ins_bett_gehen").state == "done"


@pytest.mark.usefixtures("entry")
async def test_no_wait_if_everything_is_fine_already(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a routine without anything to do."""
    aioclient_mock.post(START_URL, json={"ablauf": BEDTIME_DONE})
    response = await call(hass, "run_routine", routine="gute-nacht", wait=900)
    assert response == {"ablauf": BEDTIME_DONE}
    assert not requests(aioclient_mock, "GET", "/ablaeufe/gute-nacht")


async def test_the_live_connection_ends_the_wait(
    aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry
) -> None:
    """Test news from Hus are noticed at once, not only with the next question."""
    answers(aioclient_mock, [BEDTIME_RUNNING, BEDTIME_DONE])
    coordinator = entry.runtime_data
    waiting = asyncio.create_task(coordinator.async_wait_for_routine("gute-nacht", 60))
    await asyncio.sleep(0.01)
    assert not waiting.done()
    coordinator.async_update_listeners()
    result = await asyncio.wait_for(waiting, timeout=1)
    assert result.stand == "fertig"


async def test_the_time_is_up(aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry) -> None:
    """Test the last state counts, and that no answer is not taken for one."""
    wait = entry.runtime_data.async_wait_for_routine
    answers(aioclient_mock, [BEDTIME_RUNNING, BEDTIME_STUCK])
    assert (await wait("gute-nacht", 0.02)).stand == "haengt"

    answers(aioclient_mock, [BEDTIME_RUNNING, aiohttp.ClientError("down")])
    with pytest.raises(HusConnectionError):
        await wait("gute-nacht", 0.02)

    # Somebody has deleted it, there is nothing to wait for anymore
    aioclient_mock.clear_requests()
    aioclient_mock.get(ROUTINE_URL, status=404, json={"fehler": "Weg"})
    with pytest.raises(HusNotFoundError):
        await wait("gute-nacht", 60)


@pytest.mark.usefixtures("entry")
async def test_retry_routine(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test what is stuck is tried again, and the response says what that was."""
    answer = {"versucht": ["Garagentor"], "ablauf": BEDTIME_RUNNING}
    aioclient_mock.post(f"{ROUTINE_URL}/nachholen", json=answer)
    assert await call(hass, "retry_routine", routine="Ins Bett gehen") == answer
    assert requests(aioclient_mock, "POST", "/ablaeufe/gute-nacht/nachholen") == [{}]

    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock)
    aioclient_mock.post(
        f"{ROUTINE_URL}/nachholen", status=409, json={"fehler": "Hier hängt nichts."}
    )
    with pytest.raises(ServiceValidationError, match="Hier hängt nichts"):
        await call(hass, "retry_routine", routine="gute-nacht")


LEFT_OUT = {"id": "cover.rollladen_2", "name": "Rollladen 2 Wohnzimmer", "grund": "tuer_offen"}
HINT = "Rollladen 2 bleibt oben, die Tür steht offen."


@pytest.mark.usefixtures("entry")
async def test_set_covers(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test all covers move, or those of some areas, and the response names the others."""

    async def _answer(method: str, url: Any, data: dict[str, Any]) -> AiohttpClientMockResponse:
        some = data["id"] in ("haus", "raum:wohnzimmer")
        answer = {
            "ok": True,
            "hinweis": HINT if some else None,
            "ausgelassen": [LEFT_OUT] if some else [],
        }
        return AiohttpClientMockResponse(method, url, json=answer)

    aioclient_mock.post(f"{API}/schalten", side_effect=_answer)
    left_out = {"hinweis": HINT, "ausgelassen": [LEFT_OUT]}
    assert await call(hass, "set_covers", position=0) == left_out
    assert await call(hass, "set_covers", position=30, area_id="kueche") == {
        "hinweis": None,
        "ausgelassen": [],
    }
    areas = ["kueche", "wohnzimmer", "kueche"]
    assert await call(hass, "set_covers", position="100", area_id=areas) == left_out
    assert requests(aioclient_mock, "POST", "/schalten") == [
        {"id": "haus", "was": "pos", "wert": 0},
        {"id": "raum:kueche", "was": "pos", "wert": 30},
        {"id": "raum:kueche", "was": "pos", "wert": 100},
        {"id": "raum:wohnzimmer", "was": "pos", "wert": 100},
    ]


@pytest.mark.usefixtures("entry")
@pytest.mark.parametrize(
    ("answer", "key", "words"),
    [
        (
            {"status": 400, "json": {"fehler": "Diesen Raum gibt es nicht."}},
            "area_refused",
            ("Küche", "Diesen Raum gibt es nicht."),
        ),
        ({"exc": aiohttp.ClientError("down")}, "cannot_connect", ()),
    ],
)
async def test_a_problem_in_one_area_does_not_stop_the_others(
    hass: HomeAssistant,
    area_registry: ar.AreaRegistry,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any],
    key: str,
    words: tuple[str, ...],
) -> None:
    """Test the covers of all other areas move, and the error names the area."""
    kitchen = area_registry.async_get_or_create("Küche").id

    async def _answer(method: str, url: Any, data: dict[str, Any]) -> AiohttpClientMockResponse:
        if data["id"] != f"raum:{kitchen}":
            return AiohttpClientMockResponse(method, url, json={"ok": True, "ausgelassen": []})
        if "exc" in answer:
            raise answer["exc"]
        return AiohttpClientMockResponse(method, url, **answer)

    aioclient_mock.post(f"{API}/schalten", side_effect=_answer)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "set_covers", position=0, area_id=[kitchen, "bad", "unbekannt"])
    assert err.value.translation_key == key
    for word in words:
        assert word in str(err.value)
    assert len(requests(aioclient_mock, "POST", "/schalten")) == 3


@pytest.mark.usefixtures("entry")
async def test_an_area_home_assistant_does_not_know(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the error names at least the ID."""
    aioclient_mock.post(f"{API}/schalten", status=404, json={"fehler": "Gibt es nicht."})
    with pytest.raises(ServiceValidationError, match="keler"):
        await call(hass, "set_covers", position=0, area_id="keler")


@pytest.mark.usefixtures("entry")
async def test_get_status(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test the response contains what Hus says at this moment."""
    assert await call(hass, "get_status") == {**HOUSE_PAYLOAD, **ROUTINES_PAYLOAD}
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, haus=HOUSE_CLOSED, ablaeufe=routines())
    assert await call(hass, "get_status") == {**HOUSE_CLOSED, "ablaeufe": []}


async def test_ambiguous_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test nothing is guessed: all matches are named, and an ID settles it."""
    second = routine("gute-nacht-2", "Ins Bett gehen!")
    # Its ID is the name of another one
    third = routine("aus dem haus", "Kino")
    await setup_entry(
        hass,
        aioclient_mock,
        mock_config_entry,
        ablaeufe=routines(BEDTIME_STUCK, second, LEAVING, third),
    )
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "run_routine", routine="Ins Bett gehen")
    assert err.value.translation_key == "routine_ambiguous"
    for match in ("Ins Bett gehen [gute-nacht]", "Ins Bett gehen! [gute-nacht-2]"):
        assert match in str(err.value)
    assert {request[0] for request in aioclient_mock.mock_calls} == {"GET"}

    aioclient_mock.post(f"{API}/ablaeufe/gute-nacht-2/starten", json={"ablauf": second})
    aioclient_mock.post(f"{API}/ablaeufe/aus%20dem%20haus/starten", json={"ablauf": third})
    assert (await call(hass, "run_routine", routine="gute-nacht-2"))["ablauf"] == second
    assert (await call(hass, "run_routine", routine="aus dem haus"))["ablauf"] == third


@pytest.mark.usefixtures("entry")
async def test_unknown_routine(hass: HomeAssistant) -> None:
    """Test the error says that the name is wrong."""
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "run_routine", routine="Rasen mähen")
    assert err.value.translation_key == "routine_not_found"


@pytest.mark.usefixtures("entry")
@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("run_routine", {}),
        ("run_routine", {"routine": " "}),
        ("run_routine", {"routine": "gute-nacht", "wait": 901}),
        ("run_routine", {"routine": "gute-nacht", "wait": -1}),
        ("retry_routine", {}),
        ("set_covers", {}),
        ("set_covers", {"position": 101}),
        # A template without a result must not move the covers of the whole house
        ("set_covers", {"position": 0, "area_id": []}),
        ("get_status", {"routine": "gute-nacht"}),
    ],
)
async def test_invalid_data(hass: HomeAssistant, action: str, data: dict[str, Any]) -> None:
    """Test Home Assistant itself refuses invalid fields."""
    with pytest.raises(vol.Invalid):
        await call(hass, action, **data)


async def test_choosing_the_instance(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test entry_id is only necessary with more than one Hus."""
    first = make_entry()
    second = make_other_entry()
    first.add_to_hass(hass)
    second.add_to_hass(hass)
    mock_standard_endpoints(aioclient_mock)
    mock_standard_endpoints(
        aioclient_mock,
        base_url=OTHER_URL,
        info=OTHER_INFO,
        haus=HOUSE_CLOSED,
        ablaeufe=routines(),
    )
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "get_status")
    assert err.value.translation_key == "entry_id_required"
    assert (await call(hass, "get_status", entry_id=second.entry_id))["alles_zu"] is True

    assert await hass.config_entries.async_unload(second.entry_id)
    assert (await call(hass, "get_status"))["alles_zu"] is False
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "get_status", entry_id=second.entry_id)
    assert err.value.translation_key == "entry_not_loaded"
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "get_status", entry_id="unknown")
    assert err.value.translation_key == "entry_not_found"

    assert await hass.config_entries.async_unload(first.entry_id)
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "get_status")
    assert err.value.translation_key == "entry_not_loaded"


@pytest.mark.parametrize(
    ("action", "options", "grants"),
    [
        ("run_routine", {"routine": "gute-nacht"}, {"lesen": True, "rolllaeden": True}),
        ("retry_routine", {"routine": "gute-nacht"}, {"lesen": True}),
        ("set_covers", {"position": 20}, {"lesen": True, "ablaeufe": True}),
        ("get_status", {}, {"verbinden": True}),
    ],
)
async def test_permissions_are_independent(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    action: str,
    options: dict[str, Any],
    grants: dict[str, bool],
) -> None:
    """Don't run a disabled action, even with a legacy write scope."""
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, info={**FULL_INFO, "freigaben": grants}
    )
    if not grants.get("lesen"):
        assert not requests(aioclient_mock, "GET", "/haus")
        assert not requests(aioclient_mock, "GET", "/ablaeufe")
    aioclient_mock.mock_calls.clear()
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, action, **options)
    assert err.value.translation_key == "permission_denied"
    assert not aioclient_mock.mock_calls
