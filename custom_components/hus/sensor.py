"""Sensor platform for the Hus integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, Platform, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import ROUTINE_RUNNING, ROUTINE_STATES
from .coordinator import HusConfigEntry, HusCoordinator, HusData
from .entity import HusEntity, HusRoutineEntity, async_keep_entities, machine_key, routine_key
from .helpers import first_names
from .house_status import (
    DOOR_KINDS,
    GATE_KINDS,
    OPEN_STATES,
    WINDOW_KINDS,
    door_open_at_lock,
    longest_opening,
    missing_locks,
    openings_unknown,
    tilted_windows,
)
from .models import HusHouse, HusMachine

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class HusSensorEntityDescription(SensorEntityDescription):
    """Describe a Hus sensor entity that counts something."""

    value_fn: Callable[[HusHouse], int]
    attrs_fn: Callable[[HusHouse], dict[str, Any]]


SENSOR_DESCRIPTIONS: tuple[HusSensorEntityDescription, ...] = (
    HusSensorEntityDescription(
        key="open",
        translation_key="open",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda house: house.zahlen.offen,
        attrs_fn=lambda house: {"openings": first_names(item.name for item in house.offen)},
    ),
    HusSensorEntityDescription(
        key="lights_on",
        translation_key="lights_on",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda house: house.zahlen.lichter_an,
        attrs_fn=lambda house: {"lights": first_names(item.name for item in house.lichter)},
    ),
    HusSensorEntityDescription(
        key="not_reporting",
        translation_key="not_reporting",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda house: house.zahlen.stumm,
        attrs_fn=lambda house: {"devices": first_names(item.name for item in house.stumm)},
    ),
)

FINISH_DESCRIPTION = SensorEntityDescription(
    key="finish_time",
    translation_key="finish_time",
    device_class=SensorDeviceClass.TIMESTAMP,
)

ROUTINE_DESCRIPTION = SensorEntityDescription(
    key="routine",
    translation_key="routine",
    device_class=SensorDeviceClass.ENUM,
    options=list(ROUTINE_STATES.values()),
)


def _time(value: str | None) -> datetime | None:
    """Return a time Hus sent, if there is one."""
    return dt_util.parse_datetime(value) if value else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hus sensor entities, including routines and machines."""
    coordinator = entry.runtime_data
    async_keep_entities(
        hass,
        entry,
        Platform.SENSOR,
        async_add_entities,
        lambda: {
            **{
                description.key: partial(HusSensorEntity, coordinator, description)
                for description in SENSOR_DESCRIPTIONS
            },
            **{
                description.key: partial(HusSummarySensor, coordinator, description)
                for description in SUMMARY_DESCRIPTIONS
            },
            LONGEST_OPENING_DESCRIPTION.key: partial(
                HusOpeningDurationSensor, coordinator, LONGEST_OPENING_DESCRIPTION
            ),
            **{
                machine_key(machine.id): partial(HusFinishSensor, coordinator, machine)
                for machine in coordinator.data.house.maschinen
            },
            **{
                routine_key(ROUTINE_DESCRIPTION, routine): partial(
                    HusRoutineSensorEntity, coordinator, ROUTINE_DESCRIPTION, routine
                )
                for routine in coordinator.data.routines
            },
        },
    )


class HusSensorEntity(HusEntity, SensorEntity):
    """Sensor entity representing a number of things in the house."""

    entity_description: HusSensorEntityDescription

    # Lists of names are for dashboards and notifications, not for the history
    _unrecorded_attributes = frozenset({"openings", "lights", "devices"})

    @property
    def native_value(self) -> int | None:
        """Return the number, unless Hus has no news from Home Assistant."""
        house = self.coordinator.data.house
        return self.entity_description.value_fn(house) if house.is_connected else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the names behind the number."""
        house = self.coordinator.data.house
        return self.entity_description.attrs_fn(house) if house.is_connected else None


class HusRoutineSensorEntity(HusRoutineEntity, SensorEntity):
    """Sensor entity representing how a routine is going."""

    _unrecorded_attributes = frozenset(
        {"started_by", "stuck", "last_stuck", "started_at", "last_started_at", "routine_id"}
    )

    @property
    def native_value(self) -> str | None:
        """Return the state of the routine, None if this version does not know it."""
        return ROUTINE_STATES.get(self.routine.stand) if self.routine is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return who started the routine, what is stuck, and how it went before."""
        if (routine := self.routine) is None:
            return None
        last_run = routine.zuletzt
        return {
            "stuck": first_names(check.label for check in routine.stuck_checks),
            "waiting": routine.wartet,
            "started_at": _time(routine.gestartet_am),
            "started_by": routine.wer,
            "last_result": ROUTINE_STATES.get(last_run.stand or "") if last_run else None,
            "last_started_at": _time(last_run.gestartet_am) if last_run else None,
            "last_stuck": first_names(last_run.haengt) if last_run else [],
            "routine_id": routine.id,
        }


class HusFinishSensor(HusEntity, SensorEntity):
    """Expected finish of one cycle, unknown between cycles."""

    _unrecorded_attributes = frozenset({"machine_id", "room"})

    def __init__(self, coordinator: HusCoordinator, machine: HusMachine) -> None:
        super().__init__(coordinator, FINISH_DESCRIPTION)
        self._machine_id = machine.id
        self._attr_unique_id = f"{coordinator.config_entry.unique_id}_{machine_key(machine.id)}"
        self._attr_translation_placeholders = {"machine": machine.name}

    @property
    def machine(self) -> HusMachine | None:
        """Return current data only while Hus is connected."""
        house = self.coordinator.data.house
        if not house.is_connected:
            return None
        return next((m for m in house.maschinen if m.id == self._machine_id), None)

    @property
    def available(self) -> bool:
        """Return whether Hus has current data for this machine."""
        return super().available and self.machine is not None

    @property
    def native_value(self) -> datetime | None:
        """Return the expected finish."""
        return machine.finish_time if (machine := self.machine) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Distinguish idle from a cycle without an estimate."""
        if not (machine := self.machine):
            return None
        return {
            "machine_id": machine.id,
            "kind": machine.art,
            "room": machine.raum,
            "running": machine.laeuft,
            "approximate": machine.ungefaehr,
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        """Follow renames without changing the entity ID."""
        if (machine := self.machine) and self._attr_translation_placeholders != {
            "machine": machine.name
        }:
            self._attr_translation_placeholders = {"machine": machine.name}
            self.__dict__.pop("name", None)
        super()._handle_coordinator_update()


@dataclass(frozen=True, kw_only=True)
class HusSummaryDescription(SensorEntityDescription):
    """Describe a summary and the names of its contributing devices."""

    names_attribute: str
    read: Callable[[HusData], tuple[int | None, list[str]]]


def _tilted(data: HusData) -> tuple[int | None, list[str]]:
    house = data.house
    names = tilted_windows(house)
    known = not openings_unknown(house, WINDOW_KINDS) and house.zahlen.gekippt == len(names)
    return (len(names) if known else None), names


def _open(data: HusData, kinds: frozenset[str]) -> tuple[int | None, list[str]]:
    house = data.house
    names = [item.name for item in house.offen if item.art in kinds and item.stand in OPEN_STATES]
    known = not openings_unknown(house, kinds) and not (
        kinds == DOOR_KINDS and not names and door_open_at_lock(house)
    )
    return (len(names) if known else None), names


def _unlocked(data: HusData) -> tuple[int | None, list[str]]:
    names = data.house.unlocked_names
    return (None if missing_locks(data.house) else len(names)), names


def _running_machines(data: HusData) -> tuple[int | None, list[str]]:
    names = [machine.name for machine in data.house.maschinen if machine.laeuft is True]
    known = all(machine.laeuft is not None for machine in data.house.maschinen)
    return (len(names) if known else None), names


def _running_routines(data: HusData) -> tuple[int | None, list[str]]:
    names = [routine.name for routine in data.routines if routine.stand == ROUTINE_RUNNING]
    known = all(routine.stand in ROUTINE_STATES for routine in data.routines)
    return (len(names) if known else None), names


SUMMARY_DESCRIPTIONS = (
    HusSummaryDescription(
        key="tilted_windows",
        translation_key="tilted_windows",
        state_class=SensorStateClass.MEASUREMENT,
        names_attribute="openings",
        read=_tilted,
    ),
    HusSummaryDescription(
        key="open_exterior_doors",
        translation_key="open_exterior_doors",
        state_class=SensorStateClass.MEASUREMENT,
        names_attribute="openings",
        read=partial(_open, kinds=DOOR_KINDS),
    ),
    HusSummaryDescription(
        key="open_gates",
        translation_key="open_gates",
        state_class=SensorStateClass.MEASUREMENT,
        names_attribute="openings",
        read=partial(_open, kinds=GATE_KINDS),
    ),
    HusSummaryDescription(
        key="unlocked_locks",
        translation_key="unlocked_locks",
        state_class=SensorStateClass.MEASUREMENT,
        names_attribute="unlocked",
        read=_unlocked,
    ),
    HusSummaryDescription(
        key="running_machines",
        translation_key="running_machines",
        state_class=SensorStateClass.MEASUREMENT,
        names_attribute="machines",
        read=_running_machines,
    ),
    HusSummaryDescription(
        key="running_routines",
        translation_key="running_routines",
        state_class=SensorStateClass.MEASUREMENT,
        names_attribute="routines",
        read=_running_routines,
    ),
)

LONGEST_OPENING_DESCRIPTION = HusSummaryDescription(
    key="longest_opening_duration",
    translation_key="longest_opening_duration",
    device_class=SensorDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.MINUTES,
    state_class=SensorStateClass.MEASUREMENT,
    names_attribute="openings",
    read=lambda data: longest_opening(data.house, dt_util.utcnow()),
)


class HusSummarySensor(HusEntity, SensorEntity):
    """Show a count or duration and the names of the devices behind it."""

    entity_description: HusSummaryDescription
    _unrecorded_attributes = frozenset({"openings", "unlocked", "machines", "routines"})

    @property
    def native_value(self) -> int | None:
        """Return the summary from the current snapshot."""
        data = self.coordinator.data
        return self.entity_description.read(data)[0] if data.house.is_connected else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return known devices, including when a count is incomplete."""
        data = self.coordinator.data
        if not data.house.is_connected:
            return None
        return {
            self.entity_description.names_attribute: first_names(
                self.entity_description.read(data)[1]
            )
        }


class HusOpeningDurationSensor(HusSummarySensor):
    """Update the duration every minute using the last report."""

    async def async_added_to_hass(self) -> None:
        """Start the clock when Home Assistant adds the sensor."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._async_tick, timedelta(minutes=1), cancel_on_shutdown=True
            )
        )

    @callback
    def _async_tick(self, _now: datetime) -> None:
        """Publish elapsed minutes without refreshing the coordinator."""
        if self.available and self.coordinator.data.house.offen and self.native_value is not None:
            self.async_write_ha_state()
