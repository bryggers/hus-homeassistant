"""Actions (services) for the Hus integration."""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar, config_validation as cv

from .api import HusBadRequestError, HusNotFoundError
from .const import (
    ATTR_AREA_ID,
    ATTR_ENTRY_ID,
    ATTR_POSITION,
    ATTR_ROUTINE,
    ATTR_WAIT,
    DOMAIN,
    MAX_WAIT_SECONDS,
    SERVICE_GET_STATUS,
    SERVICE_RETRY_ROUTINE,
    SERVICE_RUN_ROUTINE,
    SERVICE_SET_COVERS,
    TARGET_AREA,
    TARGET_HOUSE,
)
from .coordinator import HusConfigEntry, HusCoordinator, HusPart
from .errors import translated_errors
from .matching import by_id_or_name
from .models import HusSwitchResult

_ENTRY: dict[vol.Marker, Any] = {vol.Optional(ATTR_ENTRY_ID): cv.string}
_ROUTINE: dict[vol.Marker, Any] = {
    **_ENTRY,
    vol.Required(ATTR_ROUTINE): vol.All(cv.string, vol.Strip, vol.Length(min=1)),
}

SCHEMA_RUN_ROUTINE = vol.Schema(
    {
        **_ROUTINE,
        vol.Optional(ATTR_WAIT, default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_WAIT_SECONDS)
        ),
    }
)
SCHEMA_RETRY_ROUTINE = vol.Schema(_ROUTINE)
SCHEMA_SET_COVERS = vol.Schema(
    {
        **_ENTRY,
        vol.Required(ATTR_POSITION): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
        # An empty list is a mistake, and must not move all covers of the house
        vol.Optional(ATTR_AREA_ID): vol.All(cv.ensure_list, vol.Length(min=1), [cv.string]),
    }
)
SCHEMA_GET_STATUS = vol.Schema(_ENTRY)


def _get_coordinator(hass: HomeAssistant, entry_id: str | None) -> HusCoordinator:
    """Resolve the target Hus coordinator from an optional config entry ID."""
    if entry_id is not None:
        entry: HusConfigEntry | None = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise _invalid("entry_not_found")
        if entry.state is not ConfigEntryState.LOADED:
            raise _invalid("entry_not_loaded")
        return entry.runtime_data

    loaded: list[HusConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not loaded:
        raise _invalid("entry_not_loaded")
    if len(loaded) > 1:
        raise _invalid("entry_id_required")
    return loaded[0].runtime_data


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    """Return a translated error for a call that makes no sense."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


async def _async_routine_id(coordinator: HusCoordinator, call: ServiceCall) -> str:
    """Return the ID of the routine a call is about."""
    wanted: str = call.data[ATTR_ROUTINE]
    matches = by_id_or_name(await coordinator.client.async_get_routines(), wanted)
    if not matches:
        raise _invalid("routine_not_found", name=wanted)
    if len(matches) > 1:
        raise _invalid(
            "routine_ambiguous",
            name=wanted,
            matches=", ".join(f"{routine.name} [{routine.id}]" for routine in matches),
        )
    return matches[0].id


async def _async_run_routine(coordinator: HusCoordinator, call: ServiceCall) -> dict[str, Any]:
    """Start a routine, and wait for its result if somebody wants to know it."""
    routine = await coordinator.client.async_start_routine(
        await _async_routine_id(coordinator, call)
    )
    await coordinator.async_refresh_parts(HusPart.ROUTINES)
    if (wait := call.data[ATTR_WAIT]) and not routine.is_settled:
        routine = await coordinator.async_wait_for_routine(routine.id, wait)
        await coordinator.async_refresh_parts(HusPart.ROUTINES)
    return {"ablauf": routine.to_dict()}


async def _async_retry_routine(coordinator: HusCoordinator, call: ServiceCall) -> dict[str, Any]:
    result = await coordinator.client.async_retry_routine(
        await _async_routine_id(coordinator, call)
    )
    await coordinator.async_refresh_parts(HusPart.ROUTINES)
    return result.to_dict()


async def _async_set_covers(coordinator: HusCoordinator, call: ServiceCall) -> dict[str, Any]:
    """Move covers with the rules of Hus: none goes down in front of an open door."""
    position: int = call.data[ATTR_POSITION]
    client = coordinator.client

    async def _async_move(area_id: str) -> HusSwitchResult:
        try:
            return await client.async_set_covers(f"{TARGET_AREA}{area_id}", position)
        except (HusBadRequestError, HusNotFoundError) as err:
            area = ar.async_get(call.hass).async_get_area(area_id)
            raise _invalid(
                "area_refused", area=area.name if area else area_id, error=err.message
            ) from err

    results: list[HusSwitchResult] = []
    if (area_ids := call.data.get(ATTR_AREA_ID)) is None:
        results.append(await client.async_set_covers(TARGET_HOUSE, position))
    else:
        # A problem in one area must not stop the others, but has to be told afterwards
        for answer in await asyncio.gather(
            *(_async_move(area_id) for area_id in dict.fromkeys(area_ids)), return_exceptions=True
        ):
            if isinstance(answer, BaseException):
                raise answer
            results.append(answer)
    return {
        "hinweis": " ".join(result.hinweis for result in results if result.hinweis) or None,
        "ausgelassen": [item.to_dict() for result in results for item in result.ausgelassen],
    }


async def _async_get_status(coordinator: HusCoordinator, _: ServiceCall) -> dict[str, Any]:
    house = await coordinator.client.async_get_house()
    routines = await coordinator.client.async_get_routines()
    return {**house.to_dict(), "ablaeufe": [routine.to_dict() for routine in routines]}


type _Handler = Callable[[HusCoordinator, ServiceCall], Coroutine[Any, Any, dict[str, Any]]]

_ACTIONS: dict[str, tuple[_Handler, vol.Schema, SupportsResponse]] = {
    SERVICE_RUN_ROUTINE: (_async_run_routine, SCHEMA_RUN_ROUTINE, SupportsResponse.OPTIONAL),
    SERVICE_RETRY_ROUTINE: (_async_retry_routine, SCHEMA_RETRY_ROUTINE, SupportsResponse.OPTIONAL),
    SERVICE_SET_COVERS: (_async_set_covers, SCHEMA_SET_COVERS, SupportsResponse.OPTIONAL),
    SERVICE_GET_STATUS: (_async_get_status, SCHEMA_GET_STATUS, SupportsResponse.ONLY),
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register all Hus domain actions."""

    def _register(
        name: str, handler: _Handler, schema: vol.Schema, supports_response: SupportsResponse
    ) -> None:
        async def _handle(call: ServiceCall) -> ServiceResponse:
            coordinator = _get_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
            permission = {
                SERVICE_GET_STATUS: "lesen",
                SERVICE_RUN_ROUTINE: "ablaeufe",
                SERVICE_RETRY_ROUTINE: "ablaeufe",
                SERVICE_SET_COVERS: "rolllaeden",
            }[name]
            if not coordinator.data.info.allows(permission):
                raise _invalid("permission_denied")
            if permission != "lesen" and not coordinator.data.info.funktionen.schalten:
                raise _invalid("display_only")
            with translated_errors():
                return await handler(coordinator, call)

        hass.services.async_register(
            DOMAIN, name, _handle, schema=schema, supports_response=supports_response
        )

    for name, (handler, schema, supports_response) in _ACTIONS.items():
        _register(name, handler, schema, supports_response)
