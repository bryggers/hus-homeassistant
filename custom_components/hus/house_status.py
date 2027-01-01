"""Interpret Hus reports for house summary entities and Assist."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from homeassistant.util import dt as dt_util

from .const import LOCK_OPEN, OPENING_KINDS, OPENING_TILTED
from .models import HusHouse

WINDOW_KINDS: Final = frozenset({"fenster"})
DOOR_KINDS: Final = frozenset({"tuer", "terrasse"})
GATE_KINDS: Final = frozenset({"tor"})
OPEN_STATES: Final = frozenset({"offen", OPENING_TILTED})
LOCK_STATES: Final = frozenset({"zu", LOCK_OPEN})


def machine_running_key(machine_id: str) -> str:
    """Return the registry key suffix of a machine's running sensor."""
    return f"machine_running_{machine_id}"


def missing_openings(house: HusHouse, kinds: frozenset[str]) -> list[str]:
    """Name contacts of the requested kinds with unreliable or missing feedback."""
    return list(
        dict.fromkeys(
            [
                item.name
                for item in (*house.stumm, *house.ungewiss)
                if item.art in kinds and not item.innen
            ]
            + [
                item.name
                for item in house.offen
                if item.art is None or (item.art in kinds and item.stand not in OPEN_STATES)
            ]
        )
    )


def openings_unknown(house: HusHouse, kinds: frozenset[str]) -> bool:
    """Return whether the requested opening counts are incomplete."""
    return (
        not house.is_connected
        or bool(missing_openings(house, kinds))
        or house.zahlen.offen != len(house.offen)
        or (
            (house.alles_zu is None or (house.alles_zu is False and not house.offen))
            and not missing_openings(house, OPENING_KINDS)
        )
    )


def tilted_windows(house: HusHouse) -> list[str]:
    """Return names of known tilted windows."""
    return [
        item.name for item in house.offen if item.art == "fenster" and item.stand == OPENING_TILTED
    ]


def door_open_at_lock(house: HusHouse) -> bool:
    """Use door contact feedback and the aggregate verdict from older Hus servers."""
    return any(item.tuer in OPEN_STATES for item in house.schloesser) or (
        house.abgeschlossen is False
        and bool(house.schloesser)
        and all(item.stand == "zu" for item in house.schloesser)
    )


def missing_locks(house: HusHouse) -> list[str]:
    """Name locks whose bolt has unreliable feedback."""
    return list(
        dict.fromkeys(
            [item.name for item in (*house.stumm, *house.ungewiss) if item.art == "schloss"]
            + [item.name for item in house.schloesser if item.stand not in LOCK_STATES]
        )
    )


def longest_opening(house: HusHouse, now: datetime) -> tuple[int | None, list[str]]:
    """Return the oldest confirmed opening and its age in whole minutes."""
    if openings_unknown(house, OPENING_KINDS) or (not house.offen and door_open_at_lock(house)):
        return None, []
    if not house.offen:
        return 0, []
    times = []
    for item in house.offen:
        try:
            since = dt_util.parse_datetime(item.seit) if item.seit else None
        except ValueError:
            return None, []
        if since is None or since.tzinfo is None or since > now:
            return None, []
        times.append(since)
    oldest = min(times)
    return int((now - oldest).total_seconds() // 60), [
        item.name for item, since in zip(house.offen, times, strict=True) if since == oldest
    ]


@dataclass(frozen=True, slots=True)
class DepartureStatus:
    """Known blockers and reasons the house cannot be confirmed secure."""

    open: list[str]
    tilted: list[str]
    unlocked: list[str]
    missing_openings: list[str]
    missing_locks: list[str]
    lock_door_open: bool
    uncertain: bool
    ready: bool | None


def departure_status(house: HusHouse) -> DepartureStatus:
    """Check all known openings, attached contacts and locks before leaving."""
    if not house.is_connected:
        return DepartureStatus([], [], [], [], [], False, True, None)
    opened = [item.name for item in house.offen if item.stand == "offen"]
    tilted = [item.name for item in house.offen if item.stand == OPENING_TILTED]
    unlocked = house.unlocked_names
    lock_door_open = door_open_at_lock(house)
    open_missing = list(
        dict.fromkeys(
            missing_openings(house, OPENING_KINDS)
            + [
                item.name
                for item in house.schloesser
                if item.tuer is not None and item.tuer not in OPEN_STATES and item.tuer != "zu"
            ]
        )
    )
    lock_missing = missing_locks(house)
    uncertain = (
        bool(open_missing or lock_missing)
        or house.alles_zu is None
        or house.zahlen.offen != len(house.offen)
        or house.zahlen.gekippt != len(tilted)
        or (bool(house.schloesser) and house.abgeschlossen is None and not unlocked)
        or (house.abgeschlossen is False and not (unlocked or lock_door_open))
    )
    blocked = bool(opened or tilted or unlocked or lock_door_open) or house.alles_zu is False
    ready = False if blocked else None if uncertain else True
    return DepartureStatus(
        opened, tilted, unlocked, open_missing, lock_missing, lock_door_open, uncertain, ready
    )
