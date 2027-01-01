"""Assist intent handlers and built-in sentences for Hus."""

from collections.abc import Callable, Coroutine, Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial
import re
from typing import TYPE_CHECKING, Any, Final

import probatio as vol

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, intent
from homeassistant.util import dt as dt_util

from .api import HusApiError, HusAuthError
from .const import (
    DOMAIN,
    INTENT_DID_ROUTINE_WORK,
    INTENT_IS_EVERYTHING_CLOSED,
    INTENT_MACHINE_FINISH,
    ROUTINE_DONE,
    ROUTINE_RUNNING,
    ROUTINE_STUCK,
    SPEECH_TIMEOUT_SECONDS,
)
from .coordinator import HusConfigEntry
from .entity import machine_key
from .house_status import (
    WINDOW_KINDS,
    departure_status,
    machine_running_key,
    missing_openings,
    openings_unknown,
    tilted_windows,
)
from .matching import by_speech, normalize, spoken_names
from .models import HusCheck, HusHouse, HusMachine, HusRoutine

if TYPE_CHECKING:
    from hassil.recognize import RecognizeResult

    from homeassistant.components.conversation import ConversationInput

INTENT_WHAT_IS_STILL_ON: Final = "HusWhatIsStillOn"
INTENT_WHICH_WINDOWS_ARE_TILTED: Final = "HusWhichWindowsAreTilted"
INTENT_CAN_LEAVE_HOUSE: Final = "HusCanLeaveHouse"

SLOT_ROUTINE: Final = "routine"
MAX_SPOKEN_NAMES: Final = 5

# Sentences of Home Assistant itself come second to these. So they leave out what it can
# answer on its own, such as "Sind alle Türen und Fenster zu?".
SENTENCES_EVERYTHING_CLOSED: dict[str, list[str]] = {
    "de": [
        "ist [jetzt|auch|wirklich] alles (zu|geschlossen|abgeschlossen|verschlossen|verriegelt)",
        "ist (im haus|zu hause) alles (zu|geschlossen|abgeschlossen|verschlossen|verriegelt)",
        "(ist|steht) [im haus|zu hause] [noch] [irgendwo] (etwas|was|irgendetwas|irgendwas) offen",
        "ist [noch] (etwas|was) (auf|gekippt)",
        "was steht [im haus|zu hause] [noch] offen",
    ],
    "en": [
        "is everything (closed|shut|locked|closed and locked) [at home|in the house]",
        "is (anything|something) [still|left] (open|unlocked) [at home|in the house]",
        "is there (anything|something) [still|left] (open|unlocked) [at home|in the house]",
    ],
}

# The names of the routines go in here. A wildcard would also take every other question
# of this kind, such as "Did the backup work?", and nobody else could answer it.
SENTENCES_ROUTINE_BY_NAME: dict[str, list[str]] = {
    "de": ["hat {name} (geklappt|funktioniert)"],
    "en": ["did {name} (work|succeed)", "has {name} (worked|succeeded)"],
}
SENTENCES_ROUTINE: dict[str, list[str]] = {
    "de": ["hat der ablauf {routine} (geklappt|funktioniert)"],
    "en": [
        "did the routine {routine} (work|succeed)",
        "has the routine {routine} (worked|succeeded)",
    ],
}

SENTENCES_STILL_ON: dict[str, list[str]] = {
    "de": ["was ist (noch|noch alles) an", "was läuft [zu hause|im haus] noch"],
    "en": ["(what is|what's) still on", "(what is|what's) still running [at home|in the house]"],
}
SENTENCES_TILTED_WINDOWS: dict[str, list[str]] = {
    "de": ["welche fenster sind [noch] gekippt"],
    "en": ["which windows are [still] tilted"],
}
SENTENCES_CAN_LEAVE: dict[str, list[str]] = {
    "de": ["kann ich [jetzt] (das haus verlassen|aus dem haus gehen)"],
    "en": ["can i [now] leave (the house|home)"],
}

SENTENCES_MACHINE: dict[str, list[str]] = {
    "de": ["wann (ist|wird) [die|der|das] {name} fertig"],
    "en": ["when (is|will) [the] {name} [be] (done|finished)", "when will [the] {name} finish"],
}
_MACHINE_NAMES = {
    "waschmaschine": ("Waschmaschine", "washing machine", "washer"),
    "trockner": ("Trockner", "Wäschetrockner", "dryer", "tumble dryer"),
    "spuelmaschine": ("Spülmaschine", "Geschirrspüler", "dishwasher"),
}

_PHRASES_DE: dict[str, str] = {
    "light_on_one": "{names} ist an.",
    "light_on": "{names} sind an.",
    "machine_running_one": "{names} läuft.",
    "machine_running": "{names} laufen.",
    "nothing_on": "Es sind keine Lichter an und es laufen keine Maschinen.",
    "still_on_uncertain": "Ob noch weitere Lichter an sind oder Maschinen laufen, weiß Hus nicht sicher.",
    "no_tilted": "Kein Fenster ist gekippt.",
    "tilted_uncertain": "Den Zustand aller Fenster kennt Hus gerade nicht.",
    "leave_yes": "Ja.",
    "leave_no": "Nein.",
    "leave_uncertain": "Hus kann nicht sicher bestätigen, dass alles zu und abgeschlossen ist.",
    "feedback_missing": "Hus fehlen Rückmeldungen.",
    "finish": "{name} ist voraussichtlich {when} fertig.",
    "no_finish": "{name} läuft, aber Hus weiß noch nicht, wann das Programm fertig ist.",
    "machine_idle": "{name} läuft gerade nicht.",
    "machine_unknown": "Hus weiß gerade nicht, ob {name} läuft.",
    "no_machine": "Ich finde keine passende Maschine.",
    "no_answer": "Hus antwortet gerade nicht.",
    "no_access": "Hus nimmt den Schlüssel von Home Assistant nicht mehr an.",
    "disconnected": "Hus ist gerade nicht mit Home Assistant verbunden und weiß es deshalb nicht.",
    "and": " und ",
    "or": " oder ",
    "more": "{count} weitere",
    "open_one": "{names} ist offen.",
    "open": "{names} sind offen.",
    "lock_door_open": "Eine Tür mit Schloss steht offen.",
    "tilted_one": "{names} ist gekippt.",
    "tilted": "{names} sind gekippt.",
    "unlocked_one": "{names} ist nicht abgeschlossen.",
    "unlocked": "{names} sind nicht abgeschlossen.",
    "silent_one": "{names} meldet sich nicht.",
    "silent": "{names} melden sich nicht.",
    "unknown_lock_one": "Ob {names} abgeschlossen ist, weiß Hus nicht.",
    "unknown_lock": "Ob {names} abgeschlossen sind, weiß Hus nicht.",
    "closed_and_locked": "Alles ist zu und abgeschlossen.",
    "closed": "Alles ist zu.",
    "not_sure": "Ob alles zu ist, weiß Hus nicht sicher.",
    "done": "Ja, {name} hat geklappt.",
    "stuck": "Nein. Bei {name} hat nicht geklappt: {checks}.",
    "stuck_somewhere": "Nein, bei {name} hat nicht alles geklappt.",
    "running": "{name} läuft noch.",
    "to_come": "Es fehlt noch: {checks}.",
    "idle_done": "{name} läuft gerade nicht. Beim letzten Mal{when} hat es geklappt.",
    "idle_stuck": "{name} läuft gerade nicht. Beim letzten Mal{when} hat nicht geklappt: {checks}.",
    "idle_stuck_somewhere": (
        "{name} läuft gerade nicht. Beim letzten Mal{when} hat nicht alles geklappt."
    ),
    "idle": "{name} läuft gerade nicht, und vom letzten Mal weiß Hus nichts.",
    "check_silent": "meldet sich nicht",
    "check_some_silent": "nicht alle melden sich",
    "not_found": "Ich finde in Hus keinen Ablauf „{name}“.",
    "which": "Welchen Ablauf meinst du: {names}?",
}
_PHRASES_EN: dict[str, str] = {
    "light_on_one": "{names} is on.",
    "light_on": "{names} are on.",
    "machine_running_one": "{names} is running.",
    "machine_running": "{names} are running.",
    "nothing_on": "No lights are on and no machines are running.",
    "still_on_uncertain": "Hus cannot confirm the status of every light and machine.",
    "no_tilted": "No windows are tilted.",
    "tilted_uncertain": "Hus cannot confirm the status of every window.",
    "leave_yes": "Yes.",
    "leave_no": "No.",
    "leave_uncertain": "Hus cannot confirm that everything is closed and locked.",
    "feedback_missing": "Hus is missing feedback.",
    "finish": "{name} should finish {when}.",
    "no_finish": "{name} is running, but Hus does not know when it will finish.",
    "machine_idle": "{name} is not running right now.",
    "machine_unknown": "Hus does not know whether {name} is running.",
    "no_machine": "I can't find a matching machine.",
    "no_answer": "Hus does not answer right now.",
    "no_access": "Hus no longer accepts the key of Home Assistant.",
    "disconnected": "Hus is not connected to Home Assistant right now, so it does not know.",
    "and": " and ",
    "or": " or ",
    "more": "{count} more",
    "open_one": "{names} is open.",
    "open": "{names} are open.",
    "lock_door_open": "A door with a lock is open.",
    "tilted_one": "{names} is tilted.",
    "tilted": "{names} are tilted.",
    "unlocked_one": "{names} is not locked.",
    "unlocked": "{names} are not locked.",
    "silent_one": "{names} does not report.",
    "silent": "{names} do not report.",
    "unknown_lock_one": "Hus does not know whether {names} is locked.",
    "unknown_lock": "Hus does not know whether {names} are locked.",
    "closed_and_locked": "Everything is closed and locked.",
    "closed": "Everything is closed.",
    "not_sure": "Hus is not sure whether everything is closed.",
    "done": "Yes, {name} worked.",
    "stuck": "No. This did not work in {name}: {checks}.",
    "stuck_somewhere": "No, not everything worked in {name}.",
    "running": "{name} is still running.",
    "to_come": "Still to come: {checks}.",
    "idle_done": "{name} is not running right now. Last time{when} it worked.",
    "idle_stuck": "{name} is not running right now. Last time{when} this did not work: {checks}.",
    "idle_stuck_somewhere": (
        "{name} is not running right now. Last time{when} not everything worked."
    ),
    "idle": "{name} is not running right now, and Hus knows nothing about the last time.",
    "check_silent": "does not report",
    "check_some_silent": "not all of them report",
    "not_found": "I can't find a routine called “{name}” in Hus.",
    "which": "Which routine do you mean: {names}?",
}

_MONTHS_DE = (
    *("Januar", "Februar", "März", "April", "Mai", "Juni"),
    *("Juli", "August", "September", "Oktober", "November", "Dezember"),
)

_NOT_IN_A_NAME = re.compile(r"[^\w'-]+")

# What to say, and what went wrong if something did
type _Answer = tuple[str, intent.IntentResponseErrorCode | None]


def _is_german(language: str) -> bool:
    return language.lower().startswith("de")


def _phrases(language: str) -> dict[str, str]:
    """Return the answers in German or, for every other language, in English."""
    return _PHRASES_DE if _is_german(language) else _PHRASES_EN


def _spoken_list(names: Sequence[str], phrases: dict[str, str], conjunction: str = "and") -> str:
    """Return names as a list that sounds natural, limited to a few."""
    spoken = list(names[:MAX_SPOKEN_NAMES])
    if more := len(names) - len(spoken):
        spoken.append(phrases["more"].format(count=more))
        conjunction = "and"
    if len(spoken) < 2:
        return "".join(spoken)
    return f"{', '.join(spoken[:-1])}{phrases[conjunction]}{spoken[-1]}"


def _about(key: str, names: Sequence[str], phrases: dict[str, str]) -> list[str]:
    """Return a sentence about some names, or nothing if there are none."""
    if not names:
        return []
    phrase = phrases[f"{key}_one" if len(names) == 1 else key]
    return [phrase.format(names=_spoken_list(names, phrases))]


def _when(timestamp: str | None, language: str, *, approximate: bool = False) -> str | None:
    """Return a time the way people say it."""
    if timestamp is None or (parsed := dt_util.parse_datetime(timestamp)) is None:
        return None
    moment = dt_util.as_local(parsed)
    days = (dt_util.now().date() - moment.date()).days
    if _is_german(language):
        day = {-1: "morgen", 0: "heute", 1: "gestern"}.get(
            days, f"am {moment.day}. {_MONTHS_DE[moment.month - 1]}"
        )
        prep = "ungefähr um" if approximate else "um"
        return f"{day} {prep} {moment:%H:%M} Uhr"
    day = {-1: "tomorrow", 0: "today", 1: "yesterday"}.get(days, f"on {moment:%B} {moment.day}")
    half = "AM" if moment.hour < 12 else "PM"
    prep = "around" if approximate else "at"
    return f"{day} {prep} {moment.hour % 12 or 12}:{moment:%M} {half}"


@dataclass(slots=True)
class _Survey:
    """What all Hus servers have answered to a question."""

    houses: dict[str, HusHouse] = field(default_factory=dict)
    routines: list[HusRoutine] = field(default_factory=list)
    # Why some of them know nothing, as keys of the phrases
    problems: set[str] = field(default_factory=set)


async def _async_ask(hass: HomeAssistant, *, about_routines: bool = False) -> _Survey:
    """Ask all Hus servers how things are at this moment.

    What the coordinator knows may be a minute old without a live connection. Nobody
    should go to bed with that.
    """
    survey = _Survey()
    entries: list[HusConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        survey.problems.add("no_answer")
    for entry in entries:
        if not entry.runtime_data.data.info.allows("lesen"):
            survey.problems.add("no_access")
            continue
        client = entry.runtime_data.client
        try:
            house = await client.async_get_house(timeout=SPEECH_TIMEOUT_SECONDS)
            if not house.is_connected:
                survey.problems.add("disconnected")
                continue
            if about_routines:
                survey.routines += await client.async_get_routines(timeout=SPEECH_TIMEOUT_SECONDS)
            survey.houses[str(entry.unique_id)] = house
        except HusAuthError:
            survey.problems.add("no_access")
        except HusApiError:
            survey.problems.add("no_answer")
    return survey


async def async_say_what_is_open(hass: HomeAssistant, language: str) -> str:
    """Answer whether everything is closed, and what is not.

    The answer fits both "Is everything closed?" and "Is anything open?".
    """
    phrases = _phrases(language)
    survey = await _async_ask(hass)
    problems = [phrases[key] for key in sorted(survey.problems)]
    houses = survey.houses.values()
    if not houses:
        return " ".join(problems)

    def _names(get_names: Callable[[HusHouse], list[str]]) -> list[str]:
        return [name for house in houses for name in get_names(house)]

    sentences = [
        *_about("open", _names(lambda house: house.open_names), phrases),
        *_about("tilted", _names(lambda house: house.tilted_names), phrases),
    ]
    if not sentences and any(house.is_lock_door_open for house in houses):
        sentences.append(phrases["lock_door_open"])
    if not sentences:
        # Say no more than Hus is sure of, and nothing at all with a problem somewhere
        locked = [house.everything_locked for house in houses if house.schloesser]
        if problems or not all(house.everything_closed for house in houses):
            sentences.append(phrases["not_sure"])
        elif locked and all(locked):
            sentences.append(phrases["closed_and_locked"])
        else:
            sentences.append(phrases["closed"])
    return " ".join(
        [
            *sentences,
            *_about("unlocked", _names(lambda house: house.unlocked_names), phrases),
            *_about("silent", _names(lambda house: house.silent_opening_names), phrases),
            *_about("unknown_lock", _names(lambda house: house.unknown_lock_names), phrases),
            *problems,
        ]
    )


def _spoken_checks(checks: Iterable[HusCheck], phrases: dict[str, str]) -> str:
    """Return points of a routine with everything that explains them."""
    labels = []
    for check in checks:
        details = check.other_devices
        if check.stumm:
            only_one = len(check.geraete) == 1
            details.append(phrases["check_silent" if only_one else "check_some_silent"])
        labels.append(f"{check.text} ({', '.join(details)})" if details else check.text)
    return _spoken_list(labels, phrases)


def _say_last_run(routine: HusRoutine, language: str) -> str:
    """Return how a routine went that is not running anymore."""
    phrases = _phrases(language)
    last_run = routine.zuletzt
    if last_run is None or last_run.stand not in (ROUTINE_DONE, ROUTINE_STUCK):
        return phrases["idle"].format(name=routine.name)
    if last_run.stand == ROUTINE_DONE:
        key = "idle_done"
    else:
        key = "idle_stuck" if last_run.haengt else "idle_stuck_somewhere"
    when = _when(last_run.gestartet_am, language)
    return phrases[key].format(
        name=routine.name,
        when=f", {when}," if when else "",
        checks=_spoken_list(last_run.haengt, phrases),
    )


def _say_routine(routine: HusRoutine, language: str) -> str:
    """Return how a routine is going, or how it went."""
    phrases = _phrases(language)
    if routine.stand == ROUTINE_DONE:
        return phrases["done"].format(name=routine.name)
    if routine.stand == ROUTINE_STUCK:
        key = "stuck" if routine.stuck_checks else "stuck_somewhere"
    elif routine.stand == ROUTINE_RUNNING:
        key = "running"
    else:
        return _say_last_run(routine, language)

    checks = _spoken_checks(routine.stuck_checks, phrases)
    sentences = [phrases[key].format(name=routine.name, checks=checks)]
    if routine.waiting_checks:
        checks = _spoken_checks(routine.waiting_checks, phrases)
        sentences.append(phrases["to_come"].format(checks=checks))
    return " ".join(sentences)


async def async_say_routine(hass: HomeAssistant, spoken: str, language: str) -> _Answer:
    """Answer whether a routine has worked, or ask which one if it is not clear."""
    phrases = _phrases(language)
    survey = await _async_ask(hass, about_routines=True)
    matches = by_speech(survey.routines, spoken)
    if len(matches) == 1:
        return _say_routine(matches[0], language), None
    if matches:
        # Assist keeps listening after an answer that ends with a question mark
        names = _spoken_list([routine.name for routine in matches], phrases, "or")
        return phrases["which"].format(names=names), None
    if survey.problems:
        # The routine may well be there
        return (
            " ".join(phrases[key] for key in sorted(survey.problems)),
            intent.IntentResponseErrorCode.FAILED_TO_HANDLE,
        )
    return (
        phrases["not_found"].format(name=spoken),
        intent.IntentResponseErrorCode.NO_VALID_TARGETS,
    )


def _machine_names(machine: HusMachine) -> set[str]:
    """Accept the Hus name, the kind, and either with a room."""
    names = {machine.name, *_MACHINE_NAMES.get(machine.art, ())}
    if machine.raum:
        names |= {
            f"{name} {prep} {machine.raum}"
            for name in names
            for prep in ("im", "in der", "in", "in the")
        }
    return {variant for name in names for variant in _variants(name)}


def _say_machine(machine: HusMachine, language: str, *, include_room: bool) -> str:
    """Never infer completion from an elapsed estimate or an idle machine."""
    phrases = _phrases(language)
    name = machine.name
    if include_room and machine.raum:
        name += f" ({machine.raum})"
    if machine.laeuft is None:
        return phrases["machine_unknown"].format(name=name)
    if not machine.laeuft:
        return phrases["machine_idle"].format(name=name)
    finish = machine.finish_time
    if not finish or finish <= dt_util.utcnow():
        return phrases["no_finish"].format(name=name)
    when = _when(machine.fertig_um, language, approximate=machine.ungefaehr)
    return phrases["finish"].format(name=name, when=when)


type _CanRead = Callable[[str, str, str], bool]


async def _async_entity_reader(hass: HomeAssistant, context: Context, assistant: str) -> _CanRead:
    """Check that the requested entity exists, is exposed and is readable."""
    registry = er.async_get(hass)
    user = await hass.auth.async_get_user(context.user_id) if context.user_id else None

    def _can_read(server: str, domain: str, key: str) -> bool:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{server}_{key}")
        return (
            entity_id is not None
            and hass.states.get(entity_id) is not None
            and (
                context.user_id is None
                or (
                    user is not None
                    and user.is_active
                    and user.permissions.check_entity(entity_id, POLICY_READ)
                )
            )
            and async_should_expose(hass, assistant, entity_id)
        )

    return _can_read


async def _async_machine_answer(
    hass: HomeAssistant, spoken: str, language: str, context: Context, assistant: str
) -> _Answer:
    """Only speak about finish sensors this person and assistant can read."""
    phrases = _phrases(language)
    can_read = await _async_entity_reader(hass, context, assistant)
    survey = await _async_ask(hass)
    wanted = _variants(spoken)
    matches = []
    for server, house in survey.houses.items():
        for machine in house.maschinen:
            if not wanted.intersection(_machine_names(machine)):
                continue
            if can_read(server, "sensor", machine_key(machine.id)):
                matches.append(machine)
    answers = [
        _say_machine(machine, language, include_room=len(matches) > 1) for machine in matches
    ]
    answers.extend(phrases[key] for key in sorted(survey.problems))
    if matches:
        return " ".join(answers), None
    if answers:
        return " ".join(answers), intent.IntentResponseErrorCode.FAILED_TO_HANDLE
    return phrases["no_machine"], intent.IntentResponseErrorCode.NO_VALID_TARGETS


async def async_setup_intents(hass: HomeAssistant) -> None:
    """Register Hus Assist intent handlers."""
    intent.async_register(hass, HusIsEverythingClosedIntentHandler())
    intent.async_register(hass, HusDidRoutineWorkIntentHandler())
    intent.async_register(hass, HusMachineFinishIntentHandler())
    for question in HOUSE_QUESTIONS:
        intent.async_register(hass, HusHouseQuestionIntentHandler(question))


class HusMachineFinishIntentHandler(intent.IntentHandler):
    """Handle 'When will the washing machine finish?'."""

    intent_type = INTENT_MACHINE_FINISH
    description = "Answers when a washing machine, dryer, or dishwasher should finish"

    @property
    def slot_schema(self) -> dict[vol.Marker, object]:
        """Accept a machine name or kind."""
        return {
            vol.Required("machine", description="Machine name or kind"): intent.non_empty_string
        }

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Return the expected finish or explain why it is unknown."""
        slots = self.async_validate_slots(intent_obj.slots)
        speech, error = await _async_machine_answer(
            intent_obj.hass,
            slots["machine"]["value"],
            intent_obj.language,
            intent_obj.context,
            intent_obj.assistant or "conversation",
        )
        response = intent_obj.create_response()
        if error is not None:
            response.async_set_error(error, speech)
        else:
            response.response_type = intent.IntentResponseType.QUERY_ANSWER
            response.async_set_speech(speech)
        return response


class HusIsEverythingClosedIntentHandler(intent.IntentHandler):
    """Handle 'Is everything closed?'."""

    intent_type = INTENT_IS_EVERYTHING_CLOSED
    description = (
        "Answers whether the whole house is closed and locked, and names all gates, doors, "
        "and windows that are open, tilted, not locked, or do not report"
    )

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Return what is open."""
        response = intent_obj.create_response()
        response.response_type = intent.IntentResponseType.QUERY_ANSWER
        response.async_set_speech(
            await async_say_what_is_open(intent_obj.hass, intent_obj.language)
        )
        return response


class HusDidRoutineWorkIntentHandler(intent.IntentHandler):
    """Handle 'Did a routine work?'."""

    intent_type = INTENT_DID_ROUTINE_WORK
    description = (
        "Answers whether a routine in Hus, such as going to bed, really did everything it "
        "should, and what is stuck"
    )

    @property
    def slot_schema(self) -> dict[vol.Marker, object]:
        """Return the slots this intent needs."""
        return {
            vol.Required(
                SLOT_ROUTINE, description="Name of the routine in Hus"
            ): intent.non_empty_string
        }

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Return how the routine went, or ask back."""
        slots = self.async_validate_slots(intent_obj.slots)
        speech, error = await async_say_routine(
            intent_obj.hass, slots[SLOT_ROUTINE]["value"], intent_obj.language
        )
        response = intent_obj.create_response()
        if error is not None:
            response.async_set_error(error, speech)
        else:
            response.response_type = intent.IntentResponseType.QUERY_ANSWER
            response.async_set_speech(speech)
        return response


def _variants(name: str) -> set[str]:
    """Return a name the way it may be written in a sentence, with or without hyphens.

    Nothing is left in there that means something in a sentence template.
    """
    written = _NOT_IN_A_NAME.sub(" ", name.casefold()).strip()
    return {variant for variant in (normalize(name), written) if variant}


def _flatten(sentences: dict[str, list[str]]) -> list[str]:
    """Return the sentences of all languages, whatever language people speak."""
    return [sentence for group in sentences.values() for sentence in group]


class HusSentences:
    """The sentences the built-in conversation agent knows for Hus."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start without any sentence."""
        self._hass = hass
        # Names of the routines of each server
        self._names: dict[str, set[str]] = {}
        self._machines: dict[str, set[str]] = {}
        self._unregister_machines: dict[str, CALLBACK_TYPE] = {}
        self._unregister_questions: CALLBACK_TYPE | None = None
        self._unregister_names: dict[str, CALLBACK_TYPE] = {}

    @callback
    def async_set_names(
        self, entry_id: str, routines: Iterable[HusRoutine], machines: Iterable[HusMachine]
    ) -> None:
        """Teach the sentences for a server, whose routines and machines come and go."""
        self._machines[entry_id] = {
            name for machine in machines for name in _machine_names(machine)
        }
        self._names[entry_id] = {
            variant
            for routine in routines
            for name in spoken_names(routine)
            for variant in _variants(name)
        }
        self._async_update()

    @callback
    def async_forget(self, entry_id: str) -> None:
        """Forget the sentences for a server that is not set up anymore."""
        self._machines.pop(entry_id, None)
        self._names.pop(entry_id, None)
        self._async_update()

    @callback
    def _async_update(self) -> None:
        """Register what is new, and unregister what nobody can answer anymore."""
        if "conversation" not in self._hass.config.components:
            return
        if self._names and self._unregister_questions is None:
            self._unregister_questions = self._async_register_questions()
        elif not self._names and self._unregister_questions is not None:
            self._unregister_questions()
            self._unregister_questions = None

        # Routines with the same name share their sentences, the answer asks back
        names = set().union(*self._names.values())
        for name in self._unregister_names.keys() - names:
            self._unregister_names.pop(name)()
        for name in sorted(names - self._unregister_names.keys()):
            self._unregister_names[name] = self._async_register(
                [sentence.format(name=name) for sentence in _flatten(SENTENCES_ROUTINE_BY_NAME)],
                partial(self._async_handle_routine, name),
            )

        machines = set().union(*self._machines.values())
        for name in self._unregister_machines.keys() - machines:
            self._unregister_machines.pop(name)()
        for name in sorted(machines - self._unregister_machines.keys()):
            self._unregister_machines[name] = self._async_register(
                [sentence.format(name=name) for sentence in _flatten(SENTENCES_MACHINE)],
                partial(self._async_handle_machine, name),
            )

    async def _async_handle_machine(
        self, name: str, user_input: ConversationInput, _result: RecognizeResult
    ) -> str | None:
        speech, error = await _async_machine_answer(
            self._hass, name, user_input.language, user_input.context, "conversation"
        )
        return None if error == intent.IntentResponseErrorCode.NO_VALID_TARGETS else speech

    def _async_register(
        self,
        sentences: list[str],
        handler: Callable[[ConversationInput, RecognizeResult], Coroutine[Any, Any, str | None]],
    ) -> CALLBACK_TYPE:
        """Teach the built-in conversation agent some sentences."""
        from homeassistant.components.conversation import (  # noqa: PLC0415
            get_agent_manager,
        )

        return get_agent_manager(self._hass).register_trigger(sentences, handler)

    @callback
    def _async_register_questions(self) -> CALLBACK_TYPE:
        """Teach the sentences that do not depend on the routines."""
        unregister = [
            self._async_register(_flatten(SENTENCES_EVERYTHING_CLOSED), self._async_handle_open),
            self._async_register(_flatten(SENTENCES_ROUTINE), self._async_handle_any_routine),
            *(
                self._async_register(
                    _flatten(question.sentences), partial(self._async_handle_house, question)
                )
                for question in HOUSE_QUESTIONS
            ),
        ]

        @callback
        def _unregister() -> None:
            for unsubscribe in unregister:
                unsubscribe()

        return _unregister

    async def _async_handle_house(
        self, question: _HouseQuestion, user_input: ConversationInput, _result: RecognizeResult
    ) -> str:
        return await _async_house_answer(
            self._hass, question, user_input.language, user_input.context, "conversation"
        )

    async def _async_handle_open(
        self, user_input: ConversationInput, _result: RecognizeResult
    ) -> str:
        return await async_say_what_is_open(self._hass, user_input.language)

    async def _async_handle_routine(
        self, name: str, user_input: ConversationInput, _result: RecognizeResult
    ) -> str:
        speech, _ = await async_say_routine(self._hass, name, user_input.language)
        return speech

    async def _async_handle_any_routine(
        self, user_input: ConversationInput, result: RecognizeResult
    ) -> str:
        spoken = str(result.entities[SLOT_ROUTINE].value).strip()
        return await self._async_handle_routine(spoken, user_input, result)


def _still_on(survey: _Survey, can_read: _CanRead, phrases: dict[str, str]) -> list[str]:
    """Report what is on without declaring everything off from an incomplete view."""
    lights: list[str] = []
    machines: list[str] = []
    uncertain = bool(survey.problems)
    for server, house in survey.houses.items():
        if can_read(server, "sensor", "lights_on"):
            lights.extend(light.name for light in house.lichter)
            uncertain |= house.zahlen.lichter_an != len(house.lichter) or any(
                item.art == "licht" for item in (*house.stumm, *house.ungewiss)
            )
        else:
            uncertain = True
        for machine in house.maschinen:
            if (
                not can_read(server, "binary_sensor", machine_running_key(machine.id))
                or machine.laeuft is None
            ):
                uncertain = True
            elif machine.laeuft:
                machines.append(machine.name)
    sentences = [
        *_about("light_on", lights, phrases),
        *_about("machine_running", machines, phrases),
    ]
    if uncertain:
        sentences.append(phrases["still_on_uncertain"])
    elif not sentences:
        sentences.append(phrases["nothing_on"])
    return sentences


def _tilted_answer(survey: _Survey, can_read: _CanRead, phrases: dict[str, str]) -> list[str]:
    """Report known tilted windows and gaps in their feedback."""
    tilted = []
    missing = []
    uncertain = bool(survey.problems)
    for server, house in survey.houses.items():
        if not can_read(server, "sensor", "tilted_windows"):
            uncertain = True
            continue
        names = tilted_windows(house)
        tilted.extend(names)
        missing.extend(missing_openings(house, WINDOW_KINDS))
        uncertain |= openings_unknown(house, WINDOW_KINDS) or len(names) != house.zahlen.gekippt
    sentences = [*_about("tilted", tilted, phrases), *_about("silent", missing, phrases)]
    if uncertain:
        sentences.append(phrases["tilted_uncertain"])
    elif not sentences:
        sentences.append(phrases["no_tilted"])
    return sentences


def _can_leave(survey: _Survey, can_read: _CanRead, phrases: dict[str, str]) -> list[str]:
    """Confirm departure only if every Hus instance gives a readable, certain verdict."""
    opened, tilted, unlocked, missing, unknown_locks = [], [], [], [], []
    lock_door_open = False
    blocked = False
    uncertain = bool(survey.problems)
    has_locks = False
    for server, house in survey.houses.items():
        if not can_read(server, "binary_sensor", "house_ready_to_leave"):
            uncertain = True
            continue
        status = departure_status(house)
        opened.extend(status.open)
        tilted.extend(status.tilted)
        unlocked.extend(status.unlocked)
        missing.extend(status.missing_openings)
        unknown_locks.extend(status.missing_locks)
        lock_door_open |= status.lock_door_open
        blocked |= status.ready is False
        uncertain |= status.uncertain
        has_locks |= bool(house.schloesser)
    reasons = [
        *_about("open", opened, phrases),
        *_about("tilted", tilted, phrases),
        *_about("unlocked", unlocked, phrases),
        *_about("silent", missing, phrases),
        *_about("unknown_lock", unknown_locks, phrases),
    ]
    if lock_door_open:
        reasons.append(phrases["lock_door_open"])
    if uncertain and not (missing or unknown_locks):
        reasons.append(phrases["feedback_missing"])
    if blocked:
        return [phrases["leave_no"], *(reasons or [phrases["not_sure"]])]
    if uncertain:
        return [phrases["leave_uncertain"], *reasons]
    return [phrases["leave_yes"], phrases["closed_and_locked" if has_locks else "closed"]]


@dataclass(frozen=True, slots=True)
class _HouseQuestion:
    intent_type: str
    description: str
    sentences: dict[str, list[str]]
    answer: Callable[[_Survey, _CanRead, dict[str, str]], list[str]]


HOUSE_QUESTIONS = (
    _HouseQuestion(
        INTENT_WHAT_IS_STILL_ON,
        "Answers which lights are on and which machines are running",
        SENTENCES_STILL_ON,
        _still_on,
    ),
    _HouseQuestion(
        INTENT_WHICH_WINDOWS_ARE_TILTED,
        "Answers which windows are tilted",
        SENTENCES_TILTED_WINDOWS,
        _tilted_answer,
    ),
    _HouseQuestion(
        INTENT_CAN_LEAVE_HOUSE,
        "Checks whether the house is ready to leave and explains what needs attention",
        SENTENCES_CAN_LEAVE,
        _can_leave,
    ),
)


async def _async_house_answer(
    hass: HomeAssistant, question: _HouseQuestion, language: str, context: Context, assistant: str
) -> str:
    phrases = _phrases(language)
    can_read = await _async_entity_reader(hass, context, assistant)
    survey = await _async_ask(hass)
    problems = [phrases[key] for key in sorted(survey.problems)]
    if not survey.houses:
        return " ".join(problems)
    return " ".join([*question.answer(survey, can_read, phrases), *problems])


class HusHouseQuestionIntentHandler(intent.IntentHandler):
    """Answer a question about the current state of the house."""

    def __init__(self, question: _HouseQuestion) -> None:
        self.intent_type = question.intent_type
        self.description = question.description
        self._question = question

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Return the house summary that this user and assistant can read."""
        response = intent_obj.create_response()
        response.response_type = intent.IntentResponseType.QUERY_ANSWER
        response.async_set_speech(
            await _async_house_answer(
                intent_obj.hass,
                self._question,
                intent_obj.language,
                intent_obj.context,
                intent_obj.assistant or "conversation",
            )
        )
        return response
