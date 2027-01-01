"""Shared fixtures and mock payloads for Hus tests."""

from collections.abc import Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hus.const import DOMAIN
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant, State

BASE_URL = "http://hus.example.net:3000"
API = f"{BASE_URL}/api/v1"
API_KEY = "hus_0123456789abcdef0123456789abcdef"
INSTANCE_ID = "11111111-1111-4111-8111-111111111111"
OTHER_URL = "http://hus2.example.net:3000"
OTHER_ID = "22222222-2222-4222-8222-222222222222"

INFO_PAYLOAD: dict[str, Any] = {
    "app": "hus",
    "version": "0.2.0",
    "instanz_id": INSTANCE_ID,
    "haushalt_name": None,
    "link": "https://hus.example.net",
    "ha_pfad": None,
    "bereich": "haushalt",
    "funktionen": {"home_assistant": True, "schalten": True, "metriken": False, "oidc": False},
}
FULL_INFO = {
    **INFO_PAYLOAD,
    "freigaben": dict.fromkeys(
        ["lesen", "ablaeufe", "rolllaeden", "namen", "sicherheit", "passkeys", "verbinden"], True
    ),
}
OTHER_INFO = {**INFO_PAYLOAD, "instanz_id": OTHER_ID, "haushalt_name": "Ferienhaus"}


def opening(name: str, state: str = "offen", kind: str = "fenster") -> dict[str, Any]:
    """Return something that is not closed."""
    return {
        "id": f"binary_sensor.{name.lower().replace(' ', '_')}",
        "name": name,
        "art": kind,
        "stand": state,
        "raum": "Wohnzimmer",
        "seit": "2026-12-22T14:32:00.000Z",
    }


def lock(name: str, state: str | None = "zu", door: str | None = None) -> dict[str, Any]:
    """Return a lock, and what the contact of its door says."""
    entity_id = f"lock.{name.lower().replace(' ', '_')}"
    return {
        "id": entity_id,
        "name": name,
        "stand": state,
        "tuer": door,
        "raum": "Garage",
        "seit": None,
    }


def silent(name: str, kind: str = "licht", *, inside: bool = False) -> dict[str, Any]:
    """Return a device that does not report."""
    entity_id = f"light.{name.lower().replace(' ', '_')}"
    return {"id": entity_id, "name": name, "art": kind, "innen": inside, "raum": "Garage"}


def house(
    *openings: dict[str, Any],
    locks: tuple[dict[str, Any], ...] = (lock("Garagentür"),),
    lights: tuple[str, ...] = (),
    not_reporting: tuple[dict[str, Any], ...] = (),
    uncertain: tuple[dict[str, Any], ...] = (),
    **changes: Any,
) -> dict[str, Any]:
    """Return the answer of GET /haus, judged by the rules of its contract."""
    lock_states = [item["stand"] for item in locks]
    outside = {"tor", "tuer", "terrasse", "fenster"}
    closed: bool | None = True
    if openings:
        closed = False
    elif any(item["art"] in outside and not item["innen"] for item in not_reporting + uncertain):
        closed = None
    locked: bool | None = None
    if "offen" in lock_states:
        locked = False
    elif lock_states and None not in lock_states:
        locked = True
    return {
        "stand": "verbunden",
        "alles_zu": closed,
        "abgeschlossen": locked,
        "offen": list(openings),
        "schloesser": list(locks),
        "lichter": [
            {"id": f"light.{name.lower().replace(' ', '_')}", "name": name, "raum": None}
            for name in lights
        ],
        "stumm": list(not_reporting),
        "ungewiss": list(uncertain),
        "maschinen": [],
        "zahlen": {
            "raeume": 14,
            "geraete": 83,
            "offen": len(openings),
            "gekippt": sum(item["stand"] == "gekippt" for item in openings),
            "lichter_an": len(lights),
            "stumm": len(not_reporting),
        },
        **changes,
    }


HOUSE_CLOSED = house()
HOUSE_PAYLOAD = house(
    opening("Garagentor", kind="tor"),
    opening("Fenster Ida", "gekippt"),
    locks=(lock("Garagentür", "offen"), lock("Haustür")),
    lights=("Esstisch", "Decke Flur"),
    not_reporting=(silent("Decke Garage"), silent("Fenster Bad", "fenster")),
)
# What Hus sends before Home Assistant has started completely
HOUSE_DISCONNECTED = house(locks=(), stand="startet", alles_zu=None, abgeschlossen=None)


def check(text: str, state: str, *devices: str, is_silent: bool = False) -> dict[str, Any]:
    """Return a point a routine is checked for."""
    return {"text": text, "stand": state, "geraete": list(devices), "stumm": is_silent}


def routine(routine_id: str, name: str, state: str = "ruht", **changes: Any) -> dict[str, Any]:
    """Return a routine."""
    checks = changes.get("punkte", [])
    return {
        "id": routine_id,
        "name": name,
        "titel": name,
        "neben": None,
        "entity": f"script.{routine_id.replace('-', '_')}",
        "pfad": f"/ablauf/{routine_id}",
        "stand": state,
        "gestartet_am": None if state == "ruht" else "2026-12-22T21:41:07.000Z",
        "wer": None if state == "ruht" else "Anna",
        "wartet": sum(item["stand"] == "wartet" for item in checks),
        "punkte": checks,
        "zuletzt": None,
        "nur_in_hus": False,
        **changes,
    }


CHECK_GATE_STUCK = check("Garagentor zu", "haengt", "Garagentor")
CHECK_LIGHTS_OK = check("Lichter aus", "gut")
CHECK_HALLWAY_WAITING = check("Flur aus", "wartet", "Decke Flur")
LAST_RUN = {"stand": "fertig", "gestartet_am": "2026-12-21T20:55:40.000Z", "haengt": []}

BEDTIME_STUCK = routine(
    "gute-nacht",
    "Ins Bett gehen",
    "haengt",
    titel="Gute Nacht",
    neben="Tor zu, Licht aus",
    punkte=[CHECK_GATE_STUCK, CHECK_LIGHTS_OK, CHECK_HALLWAY_WAITING],
    zuletzt=LAST_RUN,
)
BEDTIME_RUNNING = {
    **BEDTIME_STUCK,
    "stand": "laeuft",
    "wartet": 2,
    "punkte": [
        check("Garagentor zu", "wartet", "Garagentor"),
        CHECK_LIGHTS_OK,
        CHECK_HALLWAY_WAITING,
    ],
}
BEDTIME_DONE = {
    **BEDTIME_STUCK,
    "stand": "fertig",
    "wartet": 0,
    "punkte": [check("Garagentor zu", "gut"), CHECK_LIGHTS_OK, check("Flur aus", "gut")],
}
LEAVING = routine("aus-dem-haus", "Aus dem Haus")
ROUTINES_PAYLOAD: dict[str, Any] = {"ablaeufe": [BEDTIME_STUCK, LEAVING]}


def routines(*items: dict[str, Any]) -> dict[str, Any]:
    """Return the answer of GET /ablaeufe."""
    return {"ablaeufe": list(items)}


def connection(state: str = "verbunden", *, fixed: bool = False) -> dict[str, Any]:
    """Return the answer of GET /verbund."""
    url = None if state == "aus" else "http://ha.example.net:8123"
    return {"home_assistant": {"stand": state, "url": url, "fest": fixed}}


@pytest.fixture(autouse=True)
async def berlin_time_zone(hass: HomeAssistant) -> None:
    """Use a time zone that differs from UTC, so mixing them up is noticed."""
    await hass.config.async_set_time_zone("Europe/Berlin")


@pytest.fixture(autouse=True)
def no_deprecated_calls(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Fail if Home Assistant complains about how the integration uses it."""
    yield
    for phase in ("setup", "call"):
        complaints = [
            record.getMessage()
            for record in caplog.get_records(phase)
            if "Detected that custom integration" in record.getMessage()
        ]
        assert not complaints


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Create a standard Hus MockConfigEntry."""
    return make_entry()


def make_entry(**changes: Any) -> MockConfigEntry:
    """Create a Hus MockConfigEntry with changed arguments."""
    data = {CONF_URL: BASE_URL, CONF_API_KEY: API_KEY, **changes.pop("data", {})}
    return MockConfigEntry(
        **{
            "domain": DOMAIN,
            "title": "Hus",
            "unique_id": INSTANCE_ID,
            "data": data,
            **changes,
        }
    )


def make_other_entry() -> MockConfigEntry:
    """Create the entry of a second house."""
    return make_entry(title="Hus (Ferienhaus)", unique_id=OTHER_ID, data={CONF_URL: OTHER_URL})


@pytest.fixture
def disable_sse() -> Generator[None]:
    """Prevent background SSE task from starting during non-SSE tests."""
    with patch("custom_components.hus.coordinator.HusCoordinator.async_start_sse"):
        yield


def mock_standard_endpoints(
    aioclient_mock: AiohttpClientMocker,
    *,
    base_url: str = BASE_URL,
    **payloads: Any,
) -> None:
    """Register standard Hus GET endpoints on aioclient_mock."""
    defaults = {
        "info": INFO_PAYLOAD,
        "haus": HOUSE_PAYLOAD,
        "ablaeufe": ROUTINES_PAYLOAD,
        "verbund": connection(),
    }
    answers = {**defaults, **payloads}
    for path, payload in answers.items():
        aioclient_mock.get(f"{base_url}/api/v1/{path}", json=payload)
    for item in answers["ablaeufe"]["ablaeufe"]:
        aioclient_mock.get(f"{base_url}/api/v1/ablaeufe/{item['id']}", json={"ablauf": item})


async def setup_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    entry: MockConfigEntry,
    **payloads: Any,
) -> None:
    """Set up an entry against mocked endpoints."""
    entry.add_to_hass(hass)
    mock_standard_endpoints(aioclient_mock, **payloads)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def refresh(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    entry: MockConfigEntry,
    **payloads: Any,
) -> None:
    """Let Hus answer something else, and fetch it."""
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, **payloads)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def requests(aioclient_mock: AiohttpClientMocker, method: str, path: str) -> list[Any]:
    """Return the JSON bodies of all requests to a path."""
    return [
        body
        for called_method, url, body, _headers in aioclient_mock.mock_calls
        if called_method == method and url.path == f"/api/v1{path}"
    ]


def get_state(hass: HomeAssistant, entity_id: str) -> State:
    """Return a state that has to exist."""
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


async def advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta | float
) -> None:
    """Let time pass, and everything happen that is due by then."""
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


WASHER = {
    "id": "washer-1",
    "name": "Willi",
    "art": "waschmaschine",
    "raum": "Keller",
    "laeuft": True,
    "fertig_um": "2030-01-02T13:45:00Z",
    "ungefaehr": True,
}
