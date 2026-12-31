"""The Hus integration for Home Assistant."""

from functools import partial

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.hass_dict import HassKey

from .api import HusApiClient
from .connect import async_disconnect_home_assistant
from .const import DOMAIN, PLATFORMS
from .coordinator import HusConfigEntry, HusCoordinator
from .entity import device_info
from .intent import HusSentences
from .repairs import clear_entry_issues
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_KEY_SENTENCES: HassKey[HusSentences] = HassKey(f"{DOMAIN}_sentences")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Hus component and register domain actions."""
    hass.data[_KEY_SENTENCES] = HusSentences(hass)
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HusConfigEntry) -> bool:
    """Set up Hus from a config entry."""
    client = HusApiClient(
        entry.data[CONF_URL], entry.data[CONF_API_KEY], async_get_clientsession(hass)
    )
    coordinator = HusCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    @callback
    def _update_device() -> None:
        """Keep version and address of the device up to date."""
        dr.async_get(hass).async_get_or_create_from_info(
            config_entry_id=entry.entry_id,
            device_info=device_info(entry, coordinator.data.info),
        )

    sentences = hass.data[_KEY_SENTENCES]

    @callback
    def _update_sentences() -> None:
        """Keep the names of routines and machines in the sentences for Assist up to date."""
        sentences.async_set_names(
            entry.entry_id, coordinator.data.routines, coordinator.data.house.maschinen
        )

    for update in (_update_device, _update_sentences):
        update()
        entry.async_on_unload(coordinator.async_add_listener(update))
    entry.async_on_unload(partial(sentences.async_forget, entry.entry_id))
    coordinator.async_watch_home_assistant()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # The key works, so nobody has to enter another one after an earlier attempt failed
    for flow in list(entry.async_get_active_flows(hass, {SOURCE_REAUTH})):
        hass.config_entries.flow.async_abort(flow["flow_id"])
    # Last, so that no event arrives before the event entities listen
    coordinator.async_start_sse()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HusConfigEntry) -> bool:
    """Unload a Hus config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: HusConfigEntry) -> None:
    """Clean up what the integration has set up outside of the config entry."""
    clear_entry_issues(hass, entry.entry_id)
    await async_disconnect_home_assistant(hass, entry)
