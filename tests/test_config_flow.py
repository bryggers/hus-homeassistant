"""Tests for the Hus config, discovery, reauth, reconfigure, and options flows."""

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hus.const import CONF_POLLING_INTERVAL, CONF_SLUG, DOMAIN
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .conftest import (
    API,
    API_KEY,
    BASE_URL,
    INFO_PAYLOAD,
    INSTANCE_ID,
    OTHER_INFO,
    connection,
    make_entry,
    mock_standard_endpoints,
    setup_entry,
)

INFO_URL = f"{API}/info"
VERBUND_URL = f"{API}/verbund"
APP_URL = "http://local-hus:3000"


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Do not set up entries the flow creates."""
    with patch("custom_components.hus.async_setup_entry", return_value=True) as mock:
        yield mock


def discovery(**config: Any) -> HassioServiceInfo:
    """Return what the Supervisor passes on from the Hus app."""
    return HassioServiceInfo(config=config, name="Hus", slug="local_hus", uuid="abc123")


async def start_user_flow(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, Any]:
    """Open the form and submit it."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return dict(await hass.config_entries.flow.async_configure(result["flow_id"], user_input))


async def start_discovery(hass: HomeAssistant, info: HassioServiceInfo) -> dict[str, Any]:
    """Pass a discovery to the flow."""
    return dict(
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info
        )
    )


@pytest.mark.usefixtures("mock_setup_entry")
@pytest.mark.parametrize(
    ("household", "title"), [("Musterhaus", "Hus (Musterhaus)"), (None, "Hus")]
)
async def test_user_flow(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    household: str | None,
    title: str,
) -> None:
    """Test manual setup of a Hus that is connected already."""
    aioclient_mock.get(INFO_URL, json={**INFO_PAYLOAD, "haushalt_name": household})
    aioclient_mock.get(VERBUND_URL, json=connection())
    result = await start_user_flow(hass, {CONF_URL: f" {BASE_URL}/ ", CONF_API_KEY: f" {API_KEY} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == title
    assert result["data"] == {CONF_URL: BASE_URL, CONF_API_KEY: API_KEY}
    assert result["result"].unique_id == INSTANCE_ID


@pytest.mark.usefixtures("mock_setup_entry")
@pytest.mark.parametrize(
    ("url", "answer", "errors"),
    [
        ("ftp://hus.example.net", {"json": INFO_PAYLOAD}, {CONF_URL: "invalid_url"}),
        ("hus.example.net", {"json": INFO_PAYLOAD}, {CONF_URL: "invalid_url"}),
        ("http://[kaputt", {"json": INFO_PAYLOAD}, {CONF_URL: "invalid_url"}),
        (BASE_URL, {"status": 401, "json": {"fehler": "x"}}, {"base": "invalid_auth"}),
        (BASE_URL, {"status": 403, "text": "Forbidden"}, {"base": "access_denied"}),
        (BASE_URL, {"status": 404, "text": "Not found"}, {"base": "not_hus"}),
        # The login page of Hus 0.1, or of something in front of Hus
        (BASE_URL, {"text": "<html>Anmelden</html>"}, {"base": "not_hus"}),
        (BASE_URL, {"json": {**INFO_PAYLOAD, "app": "pleje"}}, {"base": "not_hus"}),
        (BASE_URL, {"status": 502, "text": "Bad Gateway"}, {"base": "cannot_connect"}),
        (BASE_URL, {"exc": aiohttp.ClientError("down")}, {"base": "cannot_connect"}),
        (BASE_URL, {"exc": RuntimeError("boom")}, {"base": "unknown"}),
    ],
)
async def test_user_flow_errors_and_recovery(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    url: str,
    answer: dict[str, Any],
    errors: dict[str, str],
) -> None:
    """Test every error is shown and the form can be sent again."""
    aioclient_mock.get(INFO_URL, **answer)
    result = await start_user_flow(hass, {CONF_URL: url, CONF_API_KEY: API_KEY})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == errors

    aioclient_mock.clear_requests()
    aioclient_mock.get(INFO_URL, json=INFO_PAYLOAD)
    aioclient_mock.get(VERBUND_URL, json=connection())
    retried = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: BASE_URL, CONF_API_KEY: API_KEY}
    )
    assert retried["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the same server cannot be added twice."""
    mock_config_entry.add_to_hass(hass)
    aioclient_mock.get(INFO_URL, json=INFO_PAYLOAD)
    result = await start_user_flow(hass, {CONF_URL: BASE_URL, CONF_API_KEY: API_KEY})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.usefixtures("mock_setup_entry")
@pytest.mark.parametrize("slug", ["other_hus", None])
async def test_discovery(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, slug: str | None
) -> None:
    """Test the Hus app is set up with one confirmation."""
    aioclient_mock.get(f"{APP_URL}/api/v1/info", json=INFO_PAYLOAD)
    aioclient_mock.get(f"{APP_URL}/api/v1/verbund", json=connection(fixed=True))
    # Without a slug in the message, the one the Supervisor knows is used
    slug_data = {CONF_SLUG: slug} if slug else {}
    result = await start_discovery(
        hass, discovery(host="local-hus", port=3000, api_key=API_KEY, **slug_data)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"
    assert result["description_placeholders"] == {"name": "Hus", "url": APP_URL}

    created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["data"] == {
        CONF_URL: APP_URL,
        CONF_API_KEY: API_KEY,
        CONF_SLUG: slug or "local_hus",
    }


@pytest.mark.usefixtures("mock_setup_entry")
async def test_waiting_discovery_does_not_block_the_user(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test Hus can be added by hand while its discovery is still waiting."""
    aioclient_mock.get(f"{APP_URL}/api/v1/info", json=INFO_PAYLOAD)
    aioclient_mock.get(INFO_URL, json=INFO_PAYLOAD)
    aioclient_mock.get(VERBUND_URL, json=connection())
    info = discovery(host="local-hus", port=3000, api_key=API_KEY)
    await start_discovery(hass, info)
    second = await start_discovery(hass, info)
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_in_progress"

    result = await start_user_flow(hass, {CONF_URL: BASE_URL, CONF_API_KEY: API_KEY})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert not hass.config_entries.flow.async_progress()


async def test_discovery_updates_existing_entry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test discovery corrects address, key, and slug of a known instance."""
    mock_config_entry.add_to_hass(hass)
    aioclient_mock.get(f"{APP_URL}/api/v1/info", json=INFO_PAYLOAD)
    result = await start_discovery(
        hass, discovery(host="local-hus", port=3000, api_key="hus_new", slug="local_hus")
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data == {
        CONF_URL: APP_URL,
        CONF_API_KEY: "hus_new",
        CONF_SLUG: "local_hus",
    }


@pytest.mark.parametrize(
    ("config", "answer", "reason"),
    [
        ({"api_key": API_KEY}, {}, "cannot_connect"),
        ({"host": "local-hus", "port": 3000}, {}, "invalid_auth"),
        (
            {"host": "local-hus", "port": 3000, "api_key": API_KEY},
            {"status": 401, "json": {"fehler": "x"}},
            "invalid_auth",
        ),
        (
            {"host": "local-hus", "port": 3000, "api_key": API_KEY},
            {"json": {"app": "pleje"}},
            "not_hus",
        ),
    ],
)
async def test_discovery_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config: dict[str, Any],
    answer: dict[str, Any],
    reason: str,
) -> None:
    """Test discovery is dropped if it is of no use."""
    aioclient_mock.get(f"{APP_URL}/api/v1/info", **answer)
    result = await start_discovery(hass, discovery(**config))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


@pytest.mark.usefixtures("disable_sse")
async def test_reauth_flow(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Test a rejected key can be replaced, but only by one for the same server."""
    entry = make_entry(data={CONF_SLUG: "local_hus"})
    await setup_entry(hass, aioclient_mock, entry)

    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["url"] == BASE_URL

    aioclient_mock.clear_requests()
    aioclient_mock.get(INFO_URL, status=401, json={"fehler": "abgelehnt"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "hus_bad"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(INFO_URL, json=OTHER_INFO)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "hus_other"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_instance"
    assert entry.data[CONF_API_KEY] == API_KEY

    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "hus_new"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == {
        CONF_URL: BASE_URL,
        CONF_API_KEY: "hus_new",
        CONF_SLUG: "local_hus",
    }


@pytest.mark.usefixtures("disable_sse")
async def test_reconfigure_flow(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test address and key can be changed, and an app that moved loses its slug."""
    entry = make_entry(data={CONF_SLUG: "local_hus"})
    await setup_entry(hass, aioclient_mock, entry)

    async def _reconfigure(user_input: dict[str, str]) -> dict[str, Any]:
        opened = await entry.start_reconfigure_flow(hass)
        assert opened["step_id"] == "reconfigure"
        result = await hass.config_entries.flow.async_configure(opened["flow_id"], user_input)
        await hass.async_block_till_done()
        return dict(result)

    result = await _reconfigure({CONF_URL: "kaputt", CONF_API_KEY: API_KEY})
    assert result["errors"] == {CONF_URL: "invalid_url"}
    hass.config_entries.flow.async_abort(result["flow_id"])

    result = await _reconfigure({CONF_URL: BASE_URL, CONF_API_KEY: "hus_new"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {
        CONF_URL: BASE_URL,
        CONF_API_KEY: "hus_new",
        CONF_SLUG: "local_hus",
    }

    new_url = "https://hus-new.example.net"
    info = {**INFO_PAYLOAD, "haushalt_name": "Musterhaus"}
    mock_standard_endpoints(aioclient_mock, base_url=new_url, info=info)
    result = await _reconfigure({CONF_URL: f"{new_url}/", CONF_API_KEY: "hus_new"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_URL: new_url, CONF_API_KEY: "hus_new"}
    assert entry.title == "Hus (Musterhaus)"
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("disable_sse")
@pytest.mark.parametrize("answer", [{"json": INFO_PAYLOAD}, {"exc": aiohttp.ClientError("down")}])
async def test_options_flow(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    answer: dict[str, Any],
) -> None:
    """Test settings can be changed, even while Hus does not answer."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    assert mock_config_entry.runtime_data.update_interval.total_seconds() == 60
    aioclient_mock.clear_requests()
    aioclient_mock.get(INFO_URL, **answer)
    aioclient_mock.get(VERBUND_URL, json=connection())

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "settings"

    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_POLLING_INTERVAL: 120.0}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == {CONF_POLLING_INTERVAL: 120}
    # The entry has been reloaded with the new settings
    assert mock_config_entry.runtime_data.update_interval.total_seconds() == 120
