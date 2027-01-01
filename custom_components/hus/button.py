"""Button platform for the Hus integration."""

from functools import partial

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import HusApiError, HusConflictError
from .coordinator import HusConfigEntry, HusCoordinator, HusPart
from .entity import HusEntity, HusRoutineEntity, async_keep_entities, routine_key
from .errors import translated_errors

PARALLEL_UPDATES = 1

RETRY_DESCRIPTION = ButtonEntityDescription(key="retry_stuck", translation_key="retry_stuck")
START_DESCRIPTION = ButtonEntityDescription(key="start_routine", translation_key="start_routine")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hus button entities, one of them for every routine a key can start."""
    coordinator = entry.runtime_data
    async_keep_entities(
        hass,
        entry,
        Platform.BUTTON,
        async_add_entities,
        lambda: {
            RETRY_DESCRIPTION.key: partial(HusRetryButton, coordinator, RETRY_DESCRIPTION),
            **{
                routine_key(START_DESCRIPTION, routine): None
                if routine.nur_in_hus is None
                else partial(HusStartRoutineButton, coordinator, START_DESCRIPTION, routine)
                for routine in coordinator.data.routines
                if not routine.nur_in_hus
            },
        },
    )


def _can_switch(coordinator: HusCoordinator) -> bool:
    """Return whether Hus can switch anything right now."""
    data = coordinator.data
    return (
        data.info.allows("ablaeufe") and data.house.is_connected and data.info.funktionen.schalten
    )


class HusStartRoutineButton(HusRoutineEntity, ButtonEntity):
    """Button to start a routine."""

    @property
    def available(self) -> bool:
        """Return whether Hus can start the routine right now."""
        return super().available and _can_switch(self.coordinator)

    async def async_press(self) -> None:
        """Start the routine, its sensor says how it goes."""
        with translated_errors():
            await self.coordinator.client.async_start_routine(self._routine_id)
        await self.coordinator.async_refresh_parts(HusPart.ROUTINES)


class HusRetryButton(HusEntity, ButtonEntity):
    """Button to try everything again that did not work."""

    @property
    def available(self) -> bool:
        """Return whether there is anything to try again."""
        return (
            super().available
            and _can_switch(self.coordinator)
            and any(not routine.nur_in_hus for routine in self.coordinator.data.stuck_routines)
        )

    async def async_press(self) -> None:
        """Try again what is stuck, in all routines."""
        refusal: HusApiError | None = None
        with translated_errors():
            for routine in self.coordinator.data.stuck_routines:
                if routine.nur_in_hus:
                    continue
                try:
                    await self.coordinator.client.async_retry_routine(routine.id)
                except HusConflictError:
                    # The routine has worked after all in the meantime
                    continue
                except HusApiError as err:
                    if err.status is None:
                        # Hus is gone, and would not answer for the others either
                        raise
                    # One that needs Face ID must not stop the others, but has to be told
                    refusal = refusal or err
            await self.coordinator.async_refresh_parts(HusPart.ROUTINES)
            if refusal is not None:
                raise refusal
