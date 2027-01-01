"""Tests for diagnostics, translations, icons, and brand images."""

import json
from pathlib import Path
import re
import struct
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
import yaml

from custom_components.hus.const import (
    ACTIVITY_TYPES,
    CONF_HA_USER_ID,
    DOMAIN,
    MAX_WAIT_SECONDS,
    ROUTINE_EVENT_TYPES,
    ROUTINE_STATES,
)
from custom_components.hus.diagnostics import async_get_config_entry_diagnostics
from custom_components.hus.intent import _PHRASES_DE, _PHRASES_EN
from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_custom_components

from .conftest import API_KEY, INFO_PAYLOAD, INSTANCE_ID, make_entry, setup_entry

COMPONENT = Path(__file__).parent.parent / "custom_components" / DOMAIN


def load_json(name: str) -> dict[str, Any]:
    """Load a JSON file of the integration."""
    content: dict[str, Any] = json.loads((COMPONENT / name).read_text(encoding="utf-8"))
    return content


def load_actions() -> dict[str, Any]:
    """Load the descriptions of the actions."""
    actions: dict[str, Any] = yaml.safe_load(
        (COMPONENT / "services.yaml").read_text(encoding="utf-8")
    )
    return actions


def flatten(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Return all texts of a translation file by their path."""
    texts: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            texts |= flatten(value, f"{path}.")
        else:
            texts[path] = value
    return texts


@pytest.mark.usefixtures("disable_sse")
async def test_diagnostics(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test diagnostics contain numbers, but no secrets and no names."""
    entry = make_entry(
        title="Hus (Musterhaus)", data={CONF_HA_USER_ID: "0123456789abcdef", "slug": "local_hus"}
    )
    info = {**INFO_PAYLOAD, "haushalt_name": "Musterhaus"}
    await setup_entry(hass, aioclient_mock, entry, info=info)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["entry"]["data"]["api_key"] == REDACTED
    assert diagnostics["entry"]["data"][CONF_HA_USER_ID] == REDACTED
    assert diagnostics["entry"]["data"]["slug"] == "local_hus"
    assert diagnostics["entry"]["data"]["url"] == REDACTED
    assert diagnostics["instance"]["link"] == REDACTED
    assert diagnostics["instance"]["haushalt_name"] == REDACTED
    assert diagnostics["instance"]["instanz_id"] == INSTANCE_ID
    assert diagnostics["instance"]["bereich"] == "haushalt"
    assert diagnostics["instance"]["funktionen"]["schalten"] is True
    assert diagnostics["coordinator"] == {
        "sse_connected": False,
        "consecutive_failures": 0,
        "last_update_success": True,
        "update_interval_seconds": 60.0,
    }
    assert diagnostics["house"] == {
        "stand": "verbunden",
        "alles_zu": False,
        "abgeschlossen": False,
        "zahlen": {
            "raeume": 14,
            "geraete": 83,
            "offen": 2,
            "gekippt": 1,
            "lichter_an": 2,
            "stumm": 2,
        },
        "locks_by_state": {"offen": 1, "zu": 1},
        "open_by_kind": {"tor": 1, "fenster": 1},
        "silent_by_kind": {"licht": 1, "fenster": 1},
    }
    assert diagnostics["routines"][0] == {
        "stand": "haengt",
        "wartet": 1,
        "checks_by_state": {"haengt": 1, "gut": 1, "wartet": 1},
        "zuletzt": "fertig",
    }
    assert diagnostics["routines"][1]["zuletzt"] is None
    text = json.dumps(diagnostics, ensure_ascii=False)
    for private in (
        *(API_KEY, "0123456789abcdef", "Musterhaus", "Anna", "Ida", "Garage", "Garagentor"),
        # People attach the file to a public issue, and a lock hangs on this address
        "example.net",
        "2026-12-22T21:41:07.000Z",
        *("Esstisch", "Flur", "Ins Bett gehen", "gute-nacht", "lock.", "Wohnzimmer"),
    ):
        assert private not in text


def test_translations_are_complete() -> None:
    """Test both languages have the same texts with the same placeholders."""
    assert load_json("strings.json") == load_json("translations/en.json")
    english = flatten(load_json("translations/en.json"))
    german = flatten(load_json("translations/de.json"))
    assert english.keys() == german.keys()
    for path, text in english.items():
        placeholders = sorted(re.findall(r"{\w+}", text))
        assert sorted(re.findall(r"{\w+}", german[path])) == placeholders, path


def test_answers_are_complete() -> None:
    """Test Assist has the same answers with the same placeholders in both languages."""
    assert _PHRASES_DE.keys() == _PHRASES_EN.keys()
    for key, text in _PHRASES_EN.items():
        placeholders = sorted(re.findall(r"{\w+}", text))
        assert sorted(re.findall(r"{\w+}", _PHRASES_DE[key])) == placeholders, key


def test_every_error_is_translated() -> None:
    """Test no translation key in the code lacks its text, and no text is left over."""
    code = "\n".join(path.read_text(encoding="utf-8") for path in COMPONENT.glob("*.py"))
    texts = load_json("strings.json")
    used = set(re.findall(r'_invalid\(\s*"(\w+)"', code))
    used |= set(re.findall(r'return "(\w+)", (?:None|{)', code))
    used |= set(re.findall(r'translation_key="(\w+)"\) from', code))
    assert used == texts["exceptions"].keys()

    issues = set(re.findall(r'_id\(entry\.entry_id\),\s*"(\w+)"', code))
    assert issues == texts["issues"].keys()

    connect_errors = {
        *(f"home_assistant_{problem}" for problem in ("not_found", "conflict", "failed")),
        *("cannot_connect", "invalid_auth", "invalid_url"),
    }
    setup_errors = {"access_denied", "not_hus", "redirected", "unknown"}
    assert texts["options"]["error"].keys() == connect_errors | {"access_failed"}
    assert texts["config"]["error"].keys() == connect_errors | setup_errors | {
        "pair_denied",
        "pair_expired",
        "pair_invalid",
        "pair_pending",
        "pair_rate_limit",
        "pair_unsupported",
        "app_cannot_connect",
        "redirected_reauth",
    }
    # An app that was found has no form for its address, so it is aborted with the same errors
    assert texts["config"]["abort"].keys() == setup_errors | {
        *("already_configured", "cannot_connect", "instance_changed", "invalid_auth"),
        *("reauth_successful", "reconfigure_successful", "wrong_instance"),
    }


@pytest.mark.parametrize(
    ("language", "advice"), [("en", "delete this entry"), ("de", "lösche diesen Eintrag")]
)
def test_text_for_the_entry_of_a_hus_that_is_gone(language: str, advice: str) -> None:
    """Test whoever signs in again after a reinstallation is not led in circles."""
    assert advice in load_json(f"translations/{language}.json")["config"]["abort"]["wrong_instance"]


def test_states_are_translated() -> None:
    """Test every state and every event type has a text."""
    entities = load_json("strings.json")["entity"]
    routine = entities["sensor"]["routine"]
    assert list(routine["state"]) == list(ROUTINE_STATES.values())
    assert routine["state_attributes"]["last_result"]["state"] == routine["state"]
    for key, types in (("activity", ACTIVITY_TYPES), ("routine", ROUTINE_EVENT_TYPES)):
        event_type = entities["event"][key]["state_attributes"]["event_type"]
        assert list(event_type["state"]) == list(types.values())


def test_entities_and_actions_have_names_and_icons() -> None:
    """Test entities, actions, and their fields are complete in all files."""
    texts = load_json("strings.json")
    icons = load_json("icons.json")
    actions = load_actions()
    assert {platform: set(entities) for platform, entities in texts["entity"].items()} == {
        platform: set(entities) for platform, entities in icons["entity"].items()
    }
    assert set(actions) == set(texts["services"]) == set(icons["services"])
    for name, action in actions.items():
        assert set(action["fields"]) == set(texts["services"][name]["fields"]), name


async def test_actions_are_described(hass: HomeAssistant) -> None:
    """Test services.yaml describes exactly what is registered."""
    from custom_components.hus.services import async_setup_services  # noqa: PLC0415

    async_setup_services(hass)
    actions = load_actions()
    services = hass.services.async_services_for_domain(DOMAIN)
    assert set(services) == set(actions)
    for name, service in services.items():
        assert isinstance(service.schema, vol.Schema)
        fields = {str(key): isinstance(key, vol.Required) for key in service.schema.schema}
        described = {key: field["required"] for key, field in actions[name]["fields"].items()}
        assert fields == described, name
    wait = actions["run_routine"]["fields"]["wait"]["selector"]["number"]
    assert wait["max"] == MAX_WAIT_SECONDS


async def test_brand_images(hass: HomeAssistant) -> None:
    """Test Home Assistant finds the icons, with the right size and transparent corners."""
    custom = await async_get_custom_components(hass)
    assert custom[DOMAIN].has_branding is True
    for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
        content = (COMPONENT / "brand" / name).read_bytes()
        # Width, height, bit depth, and color type 6, which has an alpha channel
        assert struct.unpack(">IIBB", content[16:26]) == (size, size, 8, 6)


def test_versions_agree() -> None:
    """Test the manifest and the project have the same version."""
    project = (COMPONENT.parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert f'\nversion = "{load_json("manifest.json")["version"]}"\n' in project
