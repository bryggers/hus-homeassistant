"""Constants for the Hus integration."""

from datetime import timedelta
from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "hus"
MANUFACTURER: Final = "Hus"

# Value of "app" in GET /api/v1/info that identifies a Hus server
APP_HUS: Final = "hus"

# Sensors first: Home Assistant writes the states in this order. An automation that
# starts with a binary sensor then finds the matching list, not the one from before.
PLATFORMS: Final[list[Platform]] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
]

# Shown in the forms, because translations must not contain addresses
EXAMPLE_URL: Final = "https://hus.example.net"

# Config entry data besides CONF_URL and CONF_API_KEY
CONF_SLUG: Final = "slug"
CONF_HA_USER_ID: Final = "ha_user_id"

# Fields of the "connect" step
CONF_CONNECT_HOME_ASSISTANT: Final = "connect_home_assistant"
CONF_HOME_ASSISTANT_URL: Final = "home_assistant_url"

# Option keys and defaults
CONF_POLLING_INTERVAL: Final = "polling_interval"
DEFAULT_POLLING_INTERVAL: Final = 60
MIN_POLLING_INTERVAL: Final = 10
MAX_POLLING_INTERVAL: Final = 3600

# Polling & SSE backoff settings
SSE_HEARTBEAT_TIMEOUT: Final = 60.0
SSE_RECONNECT_BASE_DELAY: Final = 2.0
SSE_RECONNECT_MAX_DELAY: Final = 60.0
SSE_REFRESH_COOLDOWN: Final = 0.5
POLLING_WHEN_SSE_CONNECTED: Final = timedelta(minutes=30)
API_TIMEOUT_SECONDS: Final = 15.0
# Hus asks Home Assistant before it answers, so give it more time
CONNECT_TIMEOUT_SECONDS: Final = 45.0
# Nobody waits longer for a spoken answer
SPEECH_TIMEOUT_SECONDS: Final = 5.0
UNREACHABLE_REPAIR_THRESHOLD: Final = 3
# A restart of Home Assistant takes less than that
DISCONNECTED_REPAIR_DELAY: Final = timedelta(minutes=10)

# Longest wait for the result of a routine, Hus itself forgets it after that time
MAX_WAIT_SECONDS: Final = 900
# How often to ask while waiting, if there is no live connection that says more
WAIT_INTERVAL_SECONDS: Final = 10.0

# Longest list of names in a state attribute
MAX_LISTED_NAMES: Final = 10

# Hus can be connected to it through /api/v1/verbund
APP_HOME_ASSISTANT: Final = "home_assistant"

# Connection states ("stand") in /api/v1/verbund, the first one also in /api/v1/haus
CONNECTION_UP: Final = "verbunden"
CONNECTION_BROKEN: Final = "fehler"

# Scope ("bereich") of an API key that may only read
SCOPE_READ: Final = "lesen"

# The access token handed to Hus lives as long as a long-lived access token
HA_USER_NAME: Final = "Hus"
HA_TOKEN_EXPIRATION: Final = timedelta(days=3650)

# Home Assistant bus event name
EVENT_HUS: Final = "hus_event"

# What is in front of an ID in POST /api/v1/schalten, and what stands for everything
TARGET_AREA: Final = "raum:"
TARGET_HOUSE: Final = "haus"
SWITCH_POSITION: Final = "pos"

# States ("stand") of doors, windows, and locks
OPENING_TILTED: Final = "gekippt"
LOCK_OPEN: Final = "offen"

# Kinds ("art") of silent devices that keep Hus from knowing whether everything is closed
OPENING_KINDS: Final[frozenset[str]] = frozenset({"tor", "tuer", "terrasse", "fenster"})

# States ("stand") of a routine, and what they are called in Home Assistant
ROUTINE_IDLE: Final = "ruht"
ROUTINE_RUNNING: Final = "laeuft"
ROUTINE_STUCK: Final = "haengt"
ROUTINE_DONE: Final = "fertig"
ROUTINE_STATES: Final[dict[str, str]] = {
    ROUTINE_IDLE: "idle",
    ROUTINE_RUNNING: "running",
    ROUTINE_STUCK: "stuck",
    ROUTINE_DONE: "done",
}

# States ("stand") of the points a routine is checked for
CHECK_WAITING: Final = "wartet"
CHECK_STUCK: Final = "haengt"

# Hus SSE event types
SSE_EVENT_HOUSE: Final = "haus"
SSE_EVENT_ROUTINES: Final = "ablaeufe"
SSE_EVENT_CONNECTION: Final = "verbund"
SSE_EVENT_ACTIVITY: Final = "protokoll"
SSE_EVENT_ROUTINE: Final = "ablauf"

SSE_STRUCTURED_EVENTS: Final[frozenset[str]] = frozenset({SSE_EVENT_ACTIVITY, SSE_EVENT_ROUTINE})

# Kinds ("art") of entries in the log of Hus, and their event types
ACTIVITY_TYPES: Final[dict[str, str]] = {
    "aufgeschlossen": "unlocked",
    "abgeschlossen": "locked",
    "geoeffnet": "opened",
    "geschlossen": "closed",
    "angehalten": "stopped",
    "eingeschaltet": "switched_on",
    "ausgeschaltet": "switched_off",
    "ablauf": "routine_started",
    "face_id": "passkey",
}

# What happens to a routine ("stand"), and the event types
ROUTINE_EVENT_TYPES: Final[dict[str, str]] = {
    "gestartet": "started",
    "haengt": "stuck",
    "fertig": "finished",
}

# Service / action names
SERVICE_RUN_ROUTINE: Final = "run_routine"
SERVICE_RETRY_ROUTINE: Final = "retry_routine"
SERVICE_SET_COVERS: Final = "set_covers"
SERVICE_GET_STATUS: Final = "get_status"

# Service field names
ATTR_ENTRY_ID: Final = "entry_id"
ATTR_ROUTINE: Final = "routine"
ATTR_WAIT: Final = "wait"
ATTR_POSITION: Final = "position"
ATTR_AREA_ID: Final = "area_id"

# Assist intents
INTENT_IS_EVERYTHING_CLOSED: Final = "HusIsEverythingClosed"
INTENT_DID_ROUTINE_WORK: Final = "HusDidRoutineWork"
INTENT_MACHINE_FINISH: Final = "HusMachineFinish"

# Repair issue prefixes
REPAIR_AUTH_FAILED_PREFIX: Final = "auth_failed_"
REPAIR_READ_ONLY_PREFIX: Final = "read_only_"
REPAIR_UNREACHABLE_PREFIX: Final = "unreachable_"
REPAIR_DISCONNECTED_PREFIX: Final = "disconnected_"
