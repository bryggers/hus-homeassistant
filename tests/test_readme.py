"""Test the README is right about what it shows, and leaves nothing out."""

from datetime import timedelta
from pathlib import Path
import re
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_mock_service
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
import yaml

from custom_components.hus.const import ACTIVITY_TYPES, DOMAIN, ROUTINE_EVENT_TYPES, ROUTINE_STATES
from custom_components.hus.models import HusSseEvent
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component

from .conftest import (
    API,
    HOUSE_CLOSED,
    HOUSE_PAYLOAD,
    advance,
    check,
    get_state,
    refresh,
    requests,
    setup_entry,
)

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
STUCK, COVERS, LEAVING = (
    yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", README, re.DOTALL)
)


@pytest.fixture
async def hus(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    disable_sse: None,
) -> MockConfigEntry:
    """Set up a Hus without a name for the household, like the README assumes."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    return mock_config_entry


@pytest.fixture
def notifications(hass: HomeAssistant) -> list[ServiceCall]:
    """Collect what goes to the phones."""
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "notify")
    return calls


async def automate(hass: HomeAssistant, automation: dict[str, Any]) -> None:
    """Set up an automation the way the user would."""
    config = {"automation": [{"alias": "README", **automation}]}
    assert await async_setup_component(hass, "automation", config)
    await hass.async_block_till_done()
    assert get_state(hass, "automation.readme").state == "on"


async def test_stuck_routine(
    hass: HomeAssistant, hus: MockConfigEntry, notifications: list[ServiceCall]
) -> None:
    """Test every new problem is reported, but not that a routine has started or worked."""
    await automate(hass, STUCK)
    lights = check("Lichter aus", "haengt", "Decke Flur")
    gate = check("Garagentor zu", "haengt", "Garagentor")
    for state, stuck in (
        ("gestartet", []),
        ("haengt", [gate]),
        ("haengt", [gate, lights]),
        ("fertig", []),
    ):
        payload = {"id": "gute-nacht", "name": "Ins Bett gehen", "stand": state, "haengt": stuck}
        hus.runtime_data._handle_sse_event(HusSseEvent("ablauf", payload))
        await hass.async_block_till_done()
    assert [call.data["title"] for call in notifications] == ["Ins Bett gehen"] * 2
    assert [call.data["message"] for call in notifications] == [
        "This did not work: Garagentor zu",
        "This did not work: Garagentor zu, Lichter aus",
    ]
    assert await hass.config_entries.async_unload(hus.entry_id)


@pytest.mark.parametrize(
    ("hint", "left_out"),
    [
        ("Rollladen 2 bleibt oben, die Tür steht offen.", ["tuer_offen"]),
        (None, []),
        # Hus may leave one out without a word about it
        (None, ["stumm"]),
    ],
)
async def test_covers_at_sunset(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    notifications: list[ServiceCall],
    disable_sse: None,
    hint: str | None,
    left_out: list[str],
) -> None:
    """Test all covers go down, and only one that stays up is worth a word."""
    # The house of the tests is in California, the sun sets there at a quarter to five
    freezer.move_to("2026-12-22T12:00:00-08:00")
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    covers = [{"id": "cover.rollladen_2", "name": "Rollladen 2", "grund": why} for why in left_out]
    answer = {"ok": True, "hinweis": hint, "ausgelassen": covers}
    aioclient_mock.post(f"{API}/schalten", json=answer)
    await automate(hass, COVERS)
    await advance(hass, freezer, timedelta(hours=4))
    assert not requests(aioclient_mock, "POST", "/schalten")
    await advance(hass, freezer, timedelta(hours=1))
    assert requests(aioclient_mock, "POST", "/schalten") == [
        {"id": "haus", "was": "pos", "wert": 0}
    ]
    assert [call.data["message"] for call in notifications] == ([hint] if hint else [])
    # Otherwise it waits for the next evening
    await hass.services.async_call(
        "automation", "turn_off", target={"entity_id": "automation.readme"}, blocking=True
    )


async def test_everybody_leaves(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    hus: MockConfigEntry,
    notifications: list[ServiceCall],
) -> None:
    """Test the last person to leave hears about an open window, but not about a closed one."""
    await automate(hass, LEAVING)
    for payload in (HOUSE_CLOSED, HOUSE_PAYLOAD):
        await refresh(hass, aioclient_mock, hus, haus=payload)
        hass.states.async_set("zone.home", "1")
        await hass.async_block_till_done()
        hass.states.async_set("zone.home", "0")
        await hass.async_block_till_done()
    assert [call.data["message"] for call in notifications] == [
        "Still open: Garagentor, Fenster Ida"
    ]


@pytest.mark.usefixtures("hus")
def test_everything_is_mentioned(hass: HomeAssistant) -> None:
    """Test the README names all entities, attributes, actions, events, and intents."""
    component = Path(__file__).parent.parent / "custom_components" / DOMAIN
    actions = yaml.safe_load((component / "services.yaml").read_text(encoding="utf-8"))
    for name, action in actions.items():
        assert f"`hus.{name}`" in README
        for field in action["fields"]:
            assert f"`{field}`" in README, f"{name}: {field}"
    code = (component / "const.py").read_text(encoding="utf-8")
    for name in re.findall(r'^INTENT_\w+: Final = "(\w+)"', code, re.MULTILINE):
        assert f"`{name}`" in README
    for values in (ACTIVITY_TYPES, ROUTINE_EVENT_TYPES, ROUTINE_STATES):
        for value in values.values():
            assert f"`{value}`" in README, value

    # Attributes Home Assistant adds on its own
    common = {
        *("friendly_name", "device_class", "state_class", "options", "event_type", "event_types"),
        *("id", "name", "last_event_type"),
    }
    for state in hass.states.async_all():
        for attribute in set(state.attributes) - common:
            assert f"`{attribute}`" in README, f"{state.entity_id}: {attribute}"
