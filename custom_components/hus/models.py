"""Typed data models for the Hus API v1.

Field names are those of the API, so ``to_dict`` returns what Hus sent.
"""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    CHECK_STUCK,
    CHECK_WAITING,
    CONNECTION_UP,
    LOCK_OPEN,
    OPENING_KINDS,
    OPENING_TILTED,
    ROUTINE_RUNNING,
    ROUTINE_STUCK,
    SCOPE_READ,
)


def _str(value: Any) -> str | None:
    """Return a non-empty string or None."""
    return str(value) if value is not None and value != "" else None


def _flag(value: Any) -> bool | None:
    """Return whether something is true, or None if Hus does not know."""
    return bool(value) if value is not None else None


@dataclass(frozen=True, slots=True)
class HusModel:
    """Base for everything that ends up in an action response."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dict."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class HusFeatures(HusModel):
    """What is set up on the server, from GET /api/v1/info."""

    home_assistant: bool
    schalten: bool
    metriken: bool
    oidc: bool

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusFeatures:
        """Parse feature flags from API payload."""
        return cls(
            home_assistant=bool(data.get("home_assistant", False)),
            schalten=bool(data.get("schalten", True)),
            metriken=bool(data.get("metriken", False)),
            oidc=bool(data.get("oidc", False)),
        )


@dataclass(frozen=True, slots=True)
class HusInfo:
    """Instance metadata from GET /api/v1/info."""

    version: str
    instanz_id: str
    haushalt_name: str | None
    link: str | None
    ha_pfad: str | None
    bereich: str | None
    funktionen: HusFeatures
    freigaben: frozenset[str] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusInfo:
        """Parse instance info from API payload."""
        return cls(
            version=str(data["version"]),
            instanz_id=str(data["instanz_id"]),
            haushalt_name=_str(data.get("haushalt_name")),
            link=_str(data.get("link")),
            ha_pfad=_str(data.get("ha_pfad")),
            bereich=_str(data.get("bereich")),
            freigaben=(
                frozenset(key for key, value in data["freigaben"].items() if value is True)
                if data.get("freigaben") is not None
                else None
            ),
            funktionen=HusFeatures.from_dict(data.get("funktionen") or {}),
        )

    def allows(self, permission: str) -> bool:
        """Use explicit grants where available, including a separate return connection."""
        if self.freigaben is None:
            return permission == "lesen" or (
                permission in {"verbinden", "ablaeufe", "rolllaeden"} and self.bereich != SCOPE_READ
            )
        return permission in self.freigaben and (
            permission == "verbinden" or "lesen" in self.freigaben
        )

    @property
    def is_read_only(self) -> bool:
        """Return whether the API key may only read."""
        return self.bereich == SCOPE_READ


@dataclass(frozen=True, slots=True)
class HusOpening(HusModel):
    """A gate, door, or window that is not closed."""

    id: str
    name: str
    art: str | None
    stand: str | None
    raum: str | None
    seit: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusOpening:
        """Parse an opening."""
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            art=_str(data.get("art")),
            stand=_str(data.get("stand")),
            raum=_str(data.get("raum")),
            seit=_str(data.get("seit")),
        )


@dataclass(frozen=True, slots=True)
class HusLock(HusModel):
    """A lock, whose state is None if Hus does not know it."""

    id: str
    name: str
    stand: str | None
    # What the contacts of its door say, if there are any. Since Hus 0.12
    tuer: str | None
    raum: str | None
    seit: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusLock:
        """Parse a lock."""
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            stand=_str(data.get("stand")),
            tuer=_str(data.get("tuer")),
            raum=_str(data.get("raum")),
            seit=_str(data.get("seit")),
        )


@dataclass(frozen=True, slots=True)
class HusLight(HusModel):
    """A light that is on."""

    id: str
    name: str
    raum: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusLight:
        """Parse a light."""
        return cls(id=str(data["id"]), name=str(data["name"]), raum=_str(data.get("raum")))


@dataclass(frozen=True, slots=True)
class HusSilentDevice(HusModel):
    """A device that does not report."""

    id: str
    name: str
    art: str | None
    innen: bool
    raum: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusSilentDevice:
        """Parse a silent device."""
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            art=_str(data.get("art")),
            innen=bool(data.get("innen", False)),
            raum=_str(data.get("raum")),
        )


@dataclass(frozen=True, slots=True)
class HusCounts(HusModel):
    """Numbers about the house, open ones include tilted ones."""

    raeume: int
    geraete: int
    offen: int
    gekippt: int
    lichter_an: int
    stumm: int

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusCounts:
        """Parse the counters."""
        return cls(
            raeume=int(data.get("raeume", 0)),
            geraete=int(data.get("geraete", 0)),
            offen=int(data["offen"]),
            gekippt=int(data["gekippt"]),
            lichter_an=int(data["lichter_an"]),
            stumm=int(data["stumm"]),
        )


@dataclass(frozen=True, slots=True)
class HusMachine(HusModel):
    """A machine Hus can give a finish time for, even when idle."""

    id: str
    name: str
    art: str
    raum: str | None
    laeuft: bool | None
    fertig_um: str | None
    ungefaehr: bool

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusMachine:
        """Parse one machine."""
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            art=str(data["art"]),
            raum=_str(data.get("raum")),
            laeuft=_flag(data.get("laeuft")),
            fertig_um=_str(data.get("fertig_um")),
            ungefaehr=bool(data.get("ungefaehr")),
        )

    @property
    def finish_time(self) -> datetime | None:
        """Return only a timestamp with a known time zone for a running machine."""
        if not self.laeuft or not self.fertig_um:
            return None
        moment = dt_util.parse_datetime(self.fertig_um)
        return moment if moment and moment.tzinfo else None


@dataclass(frozen=True, slots=True)
class HusHouse(HusModel):
    """Response from GET /api/v1/haus.

    While Hus has no connection to Home Assistant, it sends what it knew before. That
    says nothing about right now, so the names below are empty then.
    """

    stand: str
    alles_zu: bool | None
    abgeschlossen: bool | None
    offen: list[HusOpening]
    schloesser: list[HusLock]
    lichter: list[HusLight]
    stumm: list[HusSilentDevice]
    # Gates and locks that only listen, so nobody knows how they are. Since Hus 0.12
    ungewiss: list[HusSilentDevice]
    maschinen: list[HusMachine]
    zahlen: HusCounts

    @classmethod
    def hidden(cls) -> HusHouse:
        """No snapshot when the user has withheld access to house data."""
        return cls("gesperrt", None, None, [], [], [], [], [], [], HusCounts(0, 0, 0, 0, 0, 0))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusHouse:
        """Parse the state of the house."""
        return cls(
            stand=str(data["stand"]),
            alles_zu=_flag(data["alles_zu"]),
            abgeschlossen=_flag(data["abgeschlossen"]),
            offen=[HusOpening.from_dict(item) for item in data["offen"]],
            schloesser=[HusLock.from_dict(item) for item in data["schloesser"]],
            lichter=[HusLight.from_dict(item) for item in data["lichter"]],
            stumm=[HusSilentDevice.from_dict(item) for item in data["stumm"]],
            ungewiss=[HusSilentDevice.from_dict(item) for item in data.get("ungewiss") or []],
            maschinen=[HusMachine.from_dict(item) for item in data.get("maschinen") or []],
            zahlen=HusCounts.from_dict(data["zahlen"]),
        )

    @property
    def is_connected(self) -> bool:
        """Return whether Hus is connected to Home Assistant."""
        return self.stand == CONNECTION_UP

    @property
    def everything_closed(self) -> bool | None:
        """Return whether everything is closed, None if Hus does not know."""
        if self.is_lock_door_open:
            return False
        return self.alles_zu if self.is_connected else None

    @property
    def is_lock_door_open(self) -> bool:
        """Return whether the door of a lock is open, although the bolt is out.

        Before 0.12, Hus only listed the door itself if nobody had hidden its contact.
        """
        return self.everything_locked is False and not self.unlocked_names

    @property
    def everything_locked(self) -> bool | None:
        """Return whether everything is locked, None if Hus does not know."""
        return self.abgeschlossen if self.is_connected else None

    @property
    def open_names(self) -> list[str]:
        """Return the names of gates, doors, and windows that are open."""
        if not self.is_connected:
            return []
        return [item.name for item in self.offen if item.stand != OPENING_TILTED]

    @property
    def tilted_names(self) -> list[str]:
        """Return the names of windows that are tilted."""
        if not self.is_connected:
            return []
        return [item.name for item in self.offen if item.stand == OPENING_TILTED]

    @property
    def silent_opening_names(self) -> list[str]:
        """Return the names of gates, outer doors, and windows that do not report."""
        if not self.is_connected:
            return []
        return [
            item.name
            for item in (*self.stumm, *self.ungewiss)
            if item.art in OPENING_KINDS and not item.innen
        ]

    @property
    def unlocked_names(self) -> list[str]:
        """Return the names of locks that are not locked."""
        if not self.is_connected:
            return []
        return [item.name for item in self.schloesser if item.stand == LOCK_OPEN]

    @property
    def unknown_lock_names(self) -> list[str]:
        """Return the names of locks Hus knows nothing about."""
        if not self.is_connected:
            return []
        return [item.name for item in self.schloesser if item.stand is None]


@dataclass(frozen=True, slots=True)
class HusCheck(HusModel):
    """A point that has to be true after a routine, like 'Garage door closed'."""

    text: str
    stand: str | None
    geraete: list[str]
    stumm: bool

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusCheck:
        """Parse a point."""
        return cls(
            text=str(data["text"]),
            stand=_str(data.get("stand")),
            geraete=[str(name) for name in data.get("geraete") or []],
            stumm=bool(data.get("stumm", False)),
        )

    @property
    def other_devices(self) -> list[str]:
        """Return the devices that are not mentioned in the text already."""
        text = self.text.casefold()
        return [name for name in self.geraete if name.casefold() not in text]

    @property
    def label(self) -> str:
        """Return the point with its devices, like 'Lights off (Hallway)'."""
        if not (devices := self.other_devices):
            return self.text
        return f"{self.text} ({', '.join(devices)})"


@dataclass(frozen=True, slots=True)
class HusLastRun(HusModel):
    """How a routine went the time before."""

    stand: str | None
    gestartet_am: str | None
    haengt: list[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusLastRun:
        """Parse the last run."""
        return cls(
            stand=_str(data.get("stand")),
            gestartet_am=_str(data.get("gestartet_am")),
            haengt=[str(text) for text in data.get("haengt") or []],
        )


@dataclass(frozen=True, slots=True)
class HusRoutine(HusModel):
    """A script or scene whose effect Hus checks afterwards."""

    id: str
    name: str
    titel: str | None
    neben: str | None
    entity: str | None
    pfad: str | None
    stand: str
    gestartet_am: str | None
    wer: str | None
    wartet: int
    punkte: list[HusCheck]
    zuletzt: HusLastRun | None
    # Asks for Face ID, so no key can start it. None if Hus does not know. Since Hus 0.12
    nur_in_hus: bool | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusRoutine:
        """Parse a routine from API payload."""
        last_run = data.get("zuletzt")
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            titel=_str(data.get("titel")),
            neben=_str(data.get("neben")),
            entity=_str(data.get("entity")),
            pfad=_str(data.get("pfad")),
            stand=str(data["stand"]),
            gestartet_am=_str(data.get("gestartet_am")),
            wer=_str(data.get("wer")),
            wartet=int(data["wartet"]),
            punkte=[HusCheck.from_dict(item) for item in data.get("punkte") or []],
            zuletzt=HusLastRun.from_dict(last_run) if last_run else None,
            nur_in_hus=_flag(data.get("nur_in_hus", False)),
        )

    @property
    def is_stuck(self) -> bool:
        """Return whether something did not work."""
        return self.stand == ROUTINE_STUCK

    @property
    def is_settled(self) -> bool:
        """Return whether the result is final, unless somebody lends a hand.

        Right after the start nothing may be left to wait for, although the script has
        hardly begun. Hus still calls that running.
        """
        return self.wartet == 0 and self.stand != ROUTINE_RUNNING

    @property
    def stuck_checks(self) -> list[HusCheck]:
        """Return the points that did not work."""
        return [check for check in self.punkte if check.stand == CHECK_STUCK]

    @property
    def waiting_checks(self) -> list[HusCheck]:
        """Return the points that are still to come."""
        return [check for check in self.punkte if check.stand == CHECK_WAITING]


@dataclass(frozen=True, slots=True)
class HusRetryResult(HusModel):
    """Response from POST /api/v1/ablaeufe/{id}/nachholen."""

    versucht: list[str]
    ablauf: HusRoutine

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusRetryResult:
        """Parse what was tried again."""
        return cls(
            versucht=[str(name) for name in data.get("versucht") or []],
            ablauf=HusRoutine.from_dict(data["ablauf"]),
        )


@dataclass(frozen=True, slots=True)
class HusLeftOut(HusModel):
    """A device Hus did not switch, and why."""

    id: str
    name: str
    grund: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusLeftOut:
        """Parse a device that was left out."""
        return cls(id=str(data["id"]), name=str(data["name"]), grund=_str(data.get("grund")))


@dataclass(frozen=True, slots=True)
class HusSwitchResult(HusModel):
    """Response from POST /api/v1/schalten."""

    hinweis: str | None
    ausgelassen: list[HusLeftOut]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusSwitchResult:
        """Parse the result of switching something."""
        return cls(
            hinweis=_str(data.get("hinweis")),
            ausgelassen=[HusLeftOut.from_dict(item) for item in data.get("ausgelassen") or []],
        )


@dataclass(frozen=True, slots=True)
class HusConnection:
    """Connection of Hus to Home Assistant, from GET /api/v1/verbund."""

    stand: str
    # Hus runs as an app in Home Assistant and is connected on its own
    fest: bool
    eigener_zugang: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HusConnection:
        """Parse the connection to Home Assistant."""
        return cls(
            stand=str(data["stand"]),
            fest=bool(data.get("fest", False)),
            eigener_zugang=data.get("eigener_zugang") is True,
        )


@dataclass(frozen=True, slots=True)
class HusSseEvent:
    """Single Server-Sent Event from GET /api/v1/ereignisse."""

    event_type: str
    data: dict[str, Any]
