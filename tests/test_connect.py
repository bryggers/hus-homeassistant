"""Tests for giving Hus access to Home Assistant."""

from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.hus.const import (
    CONF_CONNECT_HOME_ASSISTANT,
    CONF_HA_USER_ID,
    CONF_HOME_ASSISTANT_URL,
    CONF_POLLING_INTERVAL,
    DOMAIN,
)
from homeassistant import config_entries
from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.auth.models import User
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .conftest import (
    API,
    API_KEY,
    BASE_URL,
    HOUSE_DISCONNECTED,
    INFO_PAYLOAD,
    connection,
    make_entry,
    mock_standard_endpoints,
    requests,
    setup_entry,
)

HA_URL = "http://ha.example.net:8123"
VERBUND_URL = f"{API}/verbund"
CONNECTED = {"app": "hus", "instanz_id": "x", "version": "0.2.0", "link": None, "ha_pfad": None}
CONNECT = {CONF_CONNECT_HOME_ASSISTANT: "read", CONF_HOME_ASSISTANT_URL: HA_URL}


@pytest.fixture(autouse=True)
async def internal_url(hass: HomeAssistant) -> None:
    """Give Home Assistant an address it can suggest."""
    await hass.config.async_update(internal_url=HA_URL)


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    """Do not set up entries the flow creates."""
    with patch("custom_components.hus.async_setup_entry", return_value=True):
        yield


async def hus_users(hass: HomeAssistant) -> list[User]:
    """Return the users that exist for Hus."""
    return [user for user in await hass.auth.async_get_users() if user.name == "Hus"]


async def open_connect(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    state: str = "aus",
    **info: Any,
) -> dict[str, Any]:
    """Go through the first form and return what follows."""
    aioclient_mock.get(f"{API}/info", json={**INFO_PAYLOAD, **info})
    aioclient_mock.get(VERBUND_URL, json=connection(state))
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_USER},
        data={CONF_URL: BASE_URL, CONF_API_KEY: API_KEY},
    )
    return dict(result)


def suggested(result: dict[str, Any]) -> dict[str, Any]:
    """Return the fields of a form with what they are filled in with."""
    fields = {}
    for key in result["data_schema"].schema:
        description = key.description or {}
        default = key.default() if callable(key.default) else None
        fields[str(key)] = description.get("suggested_value", default)
    return fields


@pytest.mark.usefixtures("mock_setup_entry")
async def test_connect(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test Hus gets a user of its own without administrator rights."""
    result = await open_connect(hass, aioclient_mock)
    assert result["step_id"] == "connect"
    assert suggested(result) == CONNECT

    aioclient_mock.post(VERBUND_URL, json=CONNECTED)
    result = dict(
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_CONNECT_HOME_ASSISTANT: "read", CONF_HOME_ASSISTANT_URL: f"{HA_URL}/"},
        )
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    [user] = await hus_users(hass)
    assert user.system_generated
    assert not user.is_admin
    assert [group.id for group in user.groups] == [GROUP_ID_READ_ONLY]
    assert user.permissions.check_entity("light.kitchen", POLICY_READ)
    assert not user.permissions.check_entity("light.kitchen", POLICY_CONTROL)
    assert result["data"] == {
        CONF_URL: BASE_URL,
        CONF_API_KEY: API_KEY,
        CONF_HA_USER_ID: user.id,
    }

    [body] = requests(aioclient_mock, "POST", "/verbund")
    token = body.pop("schluessel")
    assert body == {"app": "home_assistant", "url": HA_URL, "ersetzen": False, "nur_lesen": True}
    refresh_token = hass.auth.async_validate_access_token(token)
    assert refresh_token is not None
    assert refresh_token.user.id == user.id


@pytest.mark.usefixtures("mock_setup_entry")
@pytest.mark.parametrize(
    ("verbund", "info"),
    [
        (connection(), {}),
        # As an app in Home Assistant, Hus is connected on its own
        (connection("fehler", fixed=True), {}),
        # Hus would refuse it
        (connection("aus"), {"bereich": "lesen"}),
    ],
)
async def test_nothing_to_connect(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    verbund: dict[str, Any],
    info: dict[str, Any],
) -> None:
    """Test the form is skipped if it would be of no use."""
    aioclient_mock.get(VERBUND_URL, json=verbund)
    result = await open_connect(hass, aioclient_mock, **info)
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("mock_setup_entry")
async def test_setup_works_if_hus_does_not_name_its_connection(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test connecting is optional and never in the way."""
    aioclient_mock.get(VERBUND_URL, status=500, json={"fehler": "gestört"})
    result = await open_connect(hass, aioclient_mock)
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("mock_setup_entry")
async def test_a_broken_connection_can_be_replaced(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test a connection that is down is offered, and makes room for the new one."""
    result = await open_connect(hass, aioclient_mock, "fehler")
    assert result["step_id"] == "connect"
    aioclient_mock.post(VERBUND_URL, json=CONNECTED)
    await hass.config_entries.flow.async_configure(result["flow_id"], CONNECT)
    [body] = requests(aioclient_mock, "POST", "/verbund")
    assert body["ersetzen"] is True


@pytest.mark.usefixtures("mock_setup_entry")
async def test_skip(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test nothing is connected if the box is unticked."""
    result = await open_connect(hass, aioclient_mock)
    result = dict(
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CONNECT_HOME_ASSISTANT: "off"}
        )
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_HA_USER_ID not in result["data"]
    assert not requests(aioclient_mock, "POST", "/verbund")
    assert not await hus_users(hass)


@pytest.mark.usefixtures("mock_setup_entry")
@pytest.mark.parametrize(
    ("answer", "error", "reason"),
    [
        ({"status": 422, "json": {"fehler": "Niemand da."}}, "home_assistant_not_found", None),
        ({"status": 409, "json": {"fehler": "Schon da."}}, "home_assistant_conflict", None),
        ({"status": 401, "json": {"fehler": "x"}}, "invalid_auth", None),
        ({"status": 500, "json": {"fehler": "Oje"}}, "home_assistant_failed", None),
        ({"status": 403, "json": {"fehler": "Nein"}}, "home_assistant_failed", None),
        (
            {"exc": aiohttp.ClientError("down")},
            "cannot_connect",
            "Error communicating with Hus: down",
        ),
    ],
)
async def test_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any],
    error: str,
    reason: str | None,
) -> None:
    """Test a refused connection leaves no user behind and can be skipped."""
    result = await open_connect(hass, aioclient_mock)
    aioclient_mock.post(VERBUND_URL, **answer)
    other_url = "http://192.0.2.10:8123"
    result = dict(
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_CONNECT_HOME_ASSISTANT: "read", CONF_HOME_ASSISTANT_URL: other_url},
        )
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_HOME_ASSISTANT_URL: error}
    # The form says why, and keeps what was typed in
    assert result["description_placeholders"] == {"reason": reason or answer["json"]["fehler"]}
    assert suggested(result)[CONF_HOME_ASSISTANT_URL] == other_url
    assert not await hus_users(hass)

    result = dict(
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CONNECT_HOME_ASSISTANT: "off"}
        )
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("mock_setup_entry")
async def test_unexpected_error_leaves_no_user(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the user is removed even if something fails nobody thought of."""
    result = await open_connect(hass, aioclient_mock)
    aioclient_mock.post(VERBUND_URL, exc=RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        await hass.config_entries.flow.async_configure(result["flow_id"], CONNECT)
    assert not await hus_users(hass)


@pytest.mark.usefixtures("mock_setup_entry")
@pytest.mark.parametrize("url", ["", "ha.example.net"])
async def test_home_assistant_needs_an_address(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, url: str
) -> None:
    """Test nothing is connected while the address is incomplete."""
    result = await open_connect(hass, aioclient_mock)
    result = dict(
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_CONNECT_HOME_ASSISTANT: "read", CONF_HOME_ASSISTANT_URL: url},
        )
    )
    assert result["errors"] == {CONF_HOME_ASSISTANT_URL: "invalid_url"}
    assert not requests(aioclient_mock, "POST", "/verbund")


@pytest.mark.usefixtures("mock_setup_entry")
async def test_app_uses_the_supervisor_network(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the Hus app is offered an address that works between containers."""
    aioclient_mock.get("http://local-hus:3000/api/v1/info", json=INFO_PAYLOAD)
    aioclient_mock.get("http://local-hus:3000/api/v1/verbund", json=connection("aus"))
    config = {"host": "local-hus", "port": 3000, "api_key": API_KEY, "slug": "local_hus"}
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_HASSIO},
        data=HassioServiceInfo(config=config, name="Hus", slug="local_hus", uuid="1"),
    )
    with patch(
        "custom_components.hus.connect.get_supervisor_network_url",
        return_value="http://homeassistant:8123",
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "connect"
    assert suggested(dict(result))[CONF_HOME_ASSISTANT_URL] == "http://homeassistant:8123"


@pytest.mark.usefixtures("mock_setup_entry")
async def test_no_address_to_suggest(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the field stays empty if Home Assistant does not know its address."""
    with patch("custom_components.hus.connect.get_url", side_effect=NoURLAvailableError):
        result = await open_connect(hass, aioclient_mock)
    assert suggested(result)[CONF_HOME_ASSISTANT_URL] is None


async def open_options(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """Open the connect step in the options and return the ID of the flow."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["connect", "settings"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connect"}
    )
    assert result["step_id"] == "connect"
    return result["flow_id"]


@pytest.mark.usefixtures("disable_sse")
async def test_connect_later_through_the_options(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the options offer the same step and replace a user from before."""
    old_user = await hass.auth.async_create_system_user("Hus", group_ids=[GROUP_ID_USER])
    entry = make_entry(data={CONF_HA_USER_ID: old_user.id}, options={CONF_POLLING_INTERVAL: 30})
    await setup_entry(
        hass, aioclient_mock, entry, haus=HOUSE_DISCONNECTED, verbund=connection("aus")
    )
    flow_id = await open_options(hass, entry)
    aioclient_mock.post(VERBUND_URL, status=422, json={"fehler": "Niemand da."})
    result = await hass.config_entries.options.async_configure(flow_id, CONNECT)
    assert result["errors"] == {CONF_HOME_ASSISTANT_URL: "home_assistant_not_found"}
    assert await hus_users(hass) == [old_user]

    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock)
    aioclient_mock.post(VERBUND_URL, json=CONNECTED)
    result = await hass.config_entries.options.async_configure(flow_id, CONNECT)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY

    [user] = await hus_users(hass)
    assert user.id != old_user.id
    assert entry.data[CONF_HA_USER_ID] == user.id
    assert entry.options == {CONF_POLLING_INTERVAL: 30}
    # The entities know about the new connection without waiting for a poll
    assert entry.runtime_data.data.house.is_connected is True


@pytest.mark.usefixtures("disable_sse")
@pytest.mark.parametrize("ours", [True, False])
async def test_home_assistant_has_moved(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, ours: bool
) -> None:
    """Test our own connection makes room for one with another address, nobody else's.

    Hus only replaces a connection on its own if Home Assistant rejects the token. An
    address where nobody answers anymore could also be a restart.
    """
    data = {}
    if ours:
        old_user = await hass.auth.async_create_system_user("Hus", group_ids=[GROUP_ID_USER])
        data[CONF_HA_USER_ID] = old_user.id
    entry = make_entry(data=data)
    await setup_entry(
        hass, aioclient_mock, entry, haus=HOUSE_DISCONNECTED, verbund=connection("fehler")
    )
    flow_id = await open_options(hass, entry)

    async def _answer(method: str, url: Any, data: dict[str, Any]) -> AiohttpClientMockResponse:
        if requests(aioclient_mock, "DELETE", "/verbund/home_assistant"):
            return AiohttpClientMockResponse(method, url, json=CONNECTED)
        return AiohttpClientMockResponse(method, url, status=409, json={"fehler": "Schon da."})

    aioclient_mock.post(VERBUND_URL, side_effect=_answer)
    aioclient_mock.delete(f"{VERBUND_URL}/home_assistant", json={"getrennt": True})
    result = await hass.config_entries.options.async_configure(flow_id, CONNECT)
    await hass.async_block_till_done()
    attempts = [body["ersetzen"] for body in requests(aioclient_mock, "POST", "/verbund")]
    if ours:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert attempts == [True, False]
        [user] = await hus_users(hass)
        assert entry.data[CONF_HA_USER_ID] == user.id
    else:
        assert result["errors"] == {CONF_HOME_ASSISTANT_URL: "home_assistant_conflict"}
        assert attempts == [True]
        assert not await hus_users(hass)


@pytest.mark.parametrize("connect", [True, False])
async def test_connect_through_the_options_of_an_entry_that_is_not_loaded(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    connect: bool,
) -> None:
    """Test the step does not need the entry, and can be left without connecting."""
    mock_config_entry.add_to_hass(hass)
    mock_standard_endpoints(aioclient_mock, verbund=connection("aus"))
    aioclient_mock.post(VERBUND_URL, json=CONNECTED)
    flow_id = await open_options(hass, mock_config_entry)
    result = await hass.config_entries.options.async_configure(
        flow_id, {**CONNECT, CONF_CONNECT_HOME_ASSISTANT: "read" if connect else "off"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [user.id for user in await hus_users(hass)] == [
        *([mock_config_entry.data[CONF_HA_USER_ID]] if connect else [])
    ]
    assert (CONF_HA_USER_ID in mock_config_entry.data) is connect


@pytest.mark.usefixtures("disable_sse")
@pytest.mark.parametrize("answer", [{"json": {}}, {"exc": aiohttp.ClientError("down")}])
async def test_removing_the_entry_revokes_access(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answer: dict[str, Any]
) -> None:
    """Test the user goes, whether or not Hus can still be told about it."""
    user = await hass.auth.async_create_system_user("Hus", group_ids=[GROUP_ID_USER])
    refresh_token = await hass.auth.async_create_refresh_token(user)
    token = hass.auth.async_create_access_token(refresh_token)
    entry = make_entry(data={CONF_HA_USER_ID: user.id})
    await setup_entry(hass, aioclient_mock, entry)
    aioclient_mock.delete(f"{VERBUND_URL}/home_assistant", **answer)

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not await hus_users(hass)
    assert hass.auth.async_validate_access_token(token) is None
    assert len(requests(aioclient_mock, "DELETE", "/verbund/home_assistant")) == 1


@pytest.mark.usefixtures("disable_sse")
async def test_removing_the_entry_keeps_what_it_did_not_create(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test a connection the user made in Hus stays, and so do people."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    assert not requests(aioclient_mock, "DELETE", "/verbund/home_assistant")

    person = await hass.auth.async_create_user("Anna", group_ids=[GROUP_ID_USER])
    entry = make_entry(data={CONF_HA_USER_ID: person.id})
    entry.add_to_hass(hass)
    aioclient_mock.delete(f"{VERBUND_URL}/home_assistant", json={})
    await hass.config_entries.async_remove(entry.entry_id)
    assert await hass.auth.async_get_user(person.id) is person


@pytest.mark.usefixtures("disable_sse")
@pytest.mark.parametrize(
    ("start", "mode", "allowed", "accepted"),
    [
        (GROUP_ID_USER, "read", False, True),
        (GROUP_ID_READ_ONLY, "control", True, True),
        (GROUP_ID_READ_ONLY, "control", False, False),
        (GROUP_ID_USER, "read", False, False),
    ],
)
async def test_change_access_without_a_new_token(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    start: str,
    mode: str,
    allowed: bool,
    accepted: bool,
) -> None:
    """Keep the original user and update the rights on both sides."""
    user = await hass.auth.async_create_system_user("Hus", group_ids=[start])
    entry = make_entry(data={CONF_HA_USER_ID: user.id})
    link = connection()
    link["home_assistant"]["eigener_zugang"] = True
    info = {**INFO_PAYLOAD, "bereich": "lesen", "freigaben": {"lesen": True, "verbinden": True}}
    await setup_entry(hass, aioclient_mock, entry, info=info, verbund=link)
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "access"}
    )
    assert form["step_id"] == "access"
    if accepted:
        aioclient_mock.post(VERBUND_URL, json=CONNECTED)
    else:
        aioclient_mock.post(VERBUND_URL, status=409, json={"fehler": "Zugang hat sich geändert."})
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_CONNECT_HOME_ASSISTANT: mode}
    )
    if accepted:
        assert result["type"] is FlowResultType.CREATE_ENTRY
    else:
        assert result["errors"] == {"base": "access_failed"}
    assert user.permissions.check_entity("light.kitchen", POLICY_CONTROL) is allowed
    assert await hus_users(hass) == [user]
    assert requests(aioclient_mock, "POST", "/verbund") == [
        {"app": "home_assistant", "nur_lesen": mode == "read"}
    ]
