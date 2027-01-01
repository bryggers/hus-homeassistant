"""DataUpdateCoordinator and SSE push manager for Hus."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum, auto
import logging
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HusApiClient, HusApiError, HusAuthError, HusConnectionError
from .const import (
    CONF_POLLING_INTERVAL,
    DEFAULT_POLLING_INTERVAL,
    DISCONNECTED_REPAIR_DELAY,
    DOMAIN,
    EVENT_HUS,
    MIN_POLLING_INTERVAL,
    POLLING_WHEN_SSE_CONNECTED,
    SSE_EVENT_ACTIVITY,
    SSE_EVENT_CONNECTION,
    SSE_EVENT_HOUSE,
    SSE_EVENT_ROUTINE,
    SSE_EVENT_ROUTINES,
    SSE_RECONNECT_BASE_DELAY,
    SSE_RECONNECT_MAX_DELAY,
    SSE_REFRESH_COOLDOWN,
    SSE_STRUCTURED_EVENTS,
    UNREACHABLE_REPAIR_THRESHOLD,
    WAIT_INTERVAL_SECONDS,
)
from .errors import error_translation
from .models import HusHouse, HusInfo, HusRoutine, HusSseEvent
from .repairs import (
    clear_contact_issues,
    clear_disconnected_issue,
    create_auth_issue,
    create_disconnected_issue,
    create_unreachable_issue,
)

_LOGGER = logging.getLogger(__name__)

type HusConfigEntry = ConfigEntry[HusCoordinator]
type HusEventCallback = Callable[[dict[str, Any]], None]


class HusPart(Enum):
    """Part of the data that can be refreshed on its own."""

    INFO = auto()
    HOUSE = auto()
    ROUTINES = auto()


# What an SSE event makes outdated
_EVENT_PARTS: dict[str, frozenset[HusPart]] = {
    SSE_EVENT_HOUSE: frozenset({HusPart.HOUSE}),
    SSE_EVENT_ROUTINES: frozenset({HusPart.ROUTINES}),
    SSE_EVENT_ROUTINE: frozenset({HusPart.ROUTINES}),
    # Everything Hus knows comes from Home Assistant
    SSE_EVENT_CONNECTION: frozenset(HusPart),
}


@dataclass(frozen=True, slots=True)
class HusData:
    """Aggregated snapshot of a Hus instance."""

    info: HusInfo
    house: HusHouse
    routines: list[HusRoutine]

    @property
    def stuck_routines(self) -> list[HusRoutine]:
        """Return the routines of which something did not work."""
        return [routine for routine in self.routines if routine.is_stuck]

    def get_routine(self, routine_id: str) -> HusRoutine | None:
        """Return a routine, or None if Hus does not list it (anymore)."""
        return next((item for item in self.routines if item.id == routine_id), None)


class HusCoordinator(DataUpdateCoordinator[HusData]):
    """Coordinate Hus data via SSE push with automatic polling fallback."""

    config_entry: HusConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: HusConfigEntry,
        client: HusApiClient,
    ) -> None:
        """Initialize the Hus coordinator."""
        self.client = client
        self._polling_interval = timedelta(
            seconds=int(entry.options.get(CONF_POLLING_INTERVAL, DEFAULT_POLLING_INTERVAL))
        )
        self._sse_connected = False
        self._fetch_lock = asyncio.Lock()
        self._consecutive_failures = 0
        self._event_listeners: dict[str, list[HusEventCallback]] = {}
        self._outdated: set[HusPart] = set()
        self._cancel_disconnected: CALLBACK_TYPE | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=self._polling_interval,
        )
        # One change in the house sends several events, answer them with one refresh
        self._outdated_debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=SSE_REFRESH_COOLDOWN,
            immediate=False,
            function=self._async_refresh_outdated,
        )
        entry.async_on_unload(self._outdated_debouncer.async_shutdown)

    @property
    def sse_connected(self) -> bool:
        """Return whether the SSE event stream is currently connected."""
        return self._sse_connected

    @property
    def consecutive_failures(self) -> int:
        """Return number of consecutive failed contact attempts."""
        return self._consecutive_failures

    @callback
    def async_add_event_listener(
        self,
        event_type: str,
        listener: HusEventCallback,
    ) -> CALLBACK_TYPE:
        """Register a listener for a specific structured Hus SSE event."""
        listeners = self._event_listeners.setdefault(event_type, [])
        listeners.append(listener)

        @callback
        def _unsubscribe() -> None:
            listeners.remove(listener)

        return _unsubscribe

    async def _async_fetch(self, parts: set[HusPart]) -> dict[str, Any]:
        """Fetch parts of the data, keyed by the fields of HusData."""
        changes: dict[str, Any] = {}
        if HusPart.INFO in parts:
            changes["info"] = await self.client.async_get_info()
        info = changes.get("info") or self.data.info
        if not info.allows("lesen"):
            return {**changes, "house": HusHouse.hidden(), "routines": []}
        if HusPart.HOUSE in parts:
            changes["house"] = await self.client.async_get_house()
        if HusPart.ROUTINES in parts:
            changes["routines"] = await self.client.async_get_routines()
        return changes

    async def _async_update_data(self) -> HusData:
        """Fetch a complete snapshot from Hus."""
        async with self._fetch_lock:
            try:
                data = HusData(**await self._async_fetch(set(HusPart)))
            except HusApiError as err:
                key, placeholders = error_translation(err)
                if isinstance(err, HusAuthError):
                    create_auth_issue(self.hass, self.config_entry)
                    raise ConfigEntryAuthFailed(
                        translation_domain=DOMAIN, translation_key=key
                    ) from err
                self._consecutive_failures += 1
                if self._consecutive_failures >= UNREACHABLE_REPAIR_THRESHOLD:
                    create_unreachable_issue(self.hass, self.config_entry)
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key=key,
                    translation_placeholders=placeholders,
                    # With a live connection the next poll would be far away
                    retry_after=MIN_POLLING_INTERVAL if self._sse_connected else None,
                ) from err

            self._consecutive_failures = 0
            clear_contact_issues(self.hass, self.config_entry.entry_id)
            return data

    async def async_refresh_parts(self, *parts: HusPart) -> None:
        """Refresh the given parts immediately."""
        async with self._fetch_lock:
            try:
                changes = await self._async_fetch(set(parts))
            except HusApiError as err:
                _LOGGER.debug("Partial refresh failed: %s", err)
            else:
                self.async_set_updated_data(replace(self.data, **changes))
                return
        # Old news about open doors are worse than none, so find out whether Hus
        # answers at all
        await self.async_refresh()

    async def _async_refresh_outdated(self) -> None:
        """Refresh everything SSE events have reported as changed."""
        parts = self._outdated
        self._outdated = set()
        await self.async_refresh_parts(*parts)

    async def async_wait_for_routine(self, routine_id: str, seconds: float) -> HusRoutine:
        """Return a routine once its result is final, or when the time is up.

        The live connection says when something has changed. Asking now and then as well
        makes this work without it.
        """
        deadline = monotonic() + seconds
        changed = asyncio.Event()
        unsubscribe = self.async_add_listener(changed.set)
        try:
            while True:
                changed.clear()
                remaining = deadline - monotonic()
                try:
                    routine = await self.client.async_get_routine(routine_id)
                except HusConnectionError:
                    # The routine goes on without us, and Hus may be back in time
                    if remaining <= 0:
                        raise
                else:
                    if routine.is_settled or remaining <= 0:
                        return routine
                try:
                    async with asyncio.timeout(min(remaining, WAIT_INTERVAL_SECONDS)):
                        await changed.wait()
                except TimeoutError:
                    pass
        finally:
            unsubscribe()

    @callback
    def async_watch_home_assistant(self) -> None:
        """Say so if Hus is not connected to Home Assistant, until the entry is unloaded."""
        self.config_entry.async_on_unload(self.async_add_listener(self._async_check_connection))
        self.config_entry.async_on_unload(self._async_stop_waiting_for_connection)
        self._async_check_connection()

    @callback
    def _async_check_connection(self) -> None:
        """Give Hus some time to connect before that becomes a repair."""
        if self.data.house.is_connected or not self.data.info.allows("lesen"):
            self._async_stop_waiting_for_connection()
            clear_disconnected_issue(self.hass, self.config_entry.entry_id)
        elif self._cancel_disconnected is None:
            self._cancel_disconnected = async_call_later(
                self.hass,
                DISCONNECTED_REPAIR_DELAY,
                HassJob(self._async_still_disconnected, cancel_on_shutdown=True),
            )

    @callback
    def _async_stop_waiting_for_connection(self) -> None:
        """Forget since when Hus has not been connected."""
        if self._cancel_disconnected is not None:
            self._cancel_disconnected()
            self._cancel_disconnected = None

    @callback
    def _async_still_disconnected(self, _now: datetime) -> None:
        """Report that Hus does not get connected on its own."""
        create_disconnected_issue(self.hass, self.config_entry)

    @callback
    def _set_sse_state(self, connected: bool) -> None:
        """Adjust polling interval based on whether SSE push is active."""
        if self._sse_connected == connected:
            return
        self._sse_connected = connected
        self.update_interval = POLLING_WHEN_SSE_CONNECTED if connected else self._polling_interval
        self._schedule_refresh()
        self.async_update_listeners()

    @callback
    def async_start_sse(self) -> None:
        """Start the SSE subscription, it ends with the config entry."""
        self.config_entry.async_create_background_task(
            self.hass,
            self._async_sse_loop(),
            f"{DOMAIN}_sse_{self.config_entry.entry_id}",
        )

    async def _async_sse_loop(self) -> None:
        """Maintain the SSE connection with exponential backoff."""
        delay = SSE_RECONNECT_BASE_DELAY

        def _on_connected() -> None:
            _LOGGER.debug("Connected to Hus SSE stream")
            self._set_sse_state(True)
            # Hus does not repeat events that were missed in the meantime
            self.config_entry.async_create_task(self.hass, self.async_refresh())

        while True:
            started = monotonic()
            try:
                async for sse_event in self.client.async_stream_events(on_connected=_on_connected):
                    self._handle_sse_event(sse_event)
                # Stream ended cleanly (e.g. Hus container restart)
                _LOGGER.debug("Hus SSE stream closed by server; reconnecting")
            except HusAuthError as err:
                _LOGGER.warning("Hus rejected the API key of the SSE stream: %s", err)
                self._set_sse_state(False)
                create_auth_issue(self.hass, self.config_entry)
                self.config_entry.async_start_reauth(self.hass)
                return
            except Exception as err:
                _LOGGER.debug("Hus SSE stream interrupted: %s", err)

            self._set_sse_state(False)
            if monotonic() - started > SSE_RECONNECT_MAX_DELAY:
                # It worked for a while, so this is not another failed attempt
                delay = SSE_RECONNECT_BASE_DELAY
            await asyncio.sleep(delay)
            delay = min(delay * 2.0, SSE_RECONNECT_MAX_DELAY)

    @callback
    def _handle_sse_event(self, sse_event: HusSseEvent) -> None:
        """Dispatch an incoming SSE event to refreshes, entities, and HA bus."""
        event_type = sse_event.event_type
        _LOGGER.debug("Received Hus SSE event %s", event_type)

        if event_type in SSE_STRUCTURED_EVENTS and sse_event.data:
            self._dispatch_structured_event(event_type, sse_event.data)
        if (parts := _EVENT_PARTS.get(event_type)) is not None:
            self._outdated |= parts
            self._outdated_debouncer.async_schedule_call()

    @callback
    def _dispatch_structured_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Fire HA bus event and notify event entity listeners."""
        info = self.data.info
        if not info.allows("lesen"):
            return
        if event_type == SSE_EVENT_ACTIVITY and not info.allows(
            "passkeys" if data.get("art") == "face_id" else "sicherheit"
        ):
            return
        if not info.allows("namen") and "wer" in data:
            data = {**data, "wer": None}
        # Bus events may be recorded independently of the entity attributes.
        self.hass.bus.async_fire(
            EVENT_HUS,
            {
                **{key: data[key] for key in ("id", "art", "stand") if key in data},
                "entry_id": self.config_entry.entry_id,
                "instance_id": self.config_entry.unique_id,
                "event_type": event_type,
            },
        )
        for listener in list(self._event_listeners.get(event_type, ())):
            listener(data)
