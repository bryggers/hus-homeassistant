"""Tests for Assist: sentences, answers, and intents."""

from collections.abc import Iterator
from itertools import islice
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
from hassil.intents import Intents, SlotList, TextSlotList, WildcardSlotList
from hassil.parse_expression import parse_sentence
from hassil.recognize import recognize_all
from hassil.sample import sample_sentence
from home_assistant_intents import get_intents
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hus.const import (
    INTENT_DID_ROUTINE_WORK,
    INTENT_IS_EVERYTHING_CLOSED,
    INTENT_MACHINE_FINISH,
)
from custom_components.hus.intent import (
    INTENT_CAN_LEAVE_HOUSE,
    INTENT_WHAT_IS_STILL_ON,
    INTENT_WHICH_WINDOWS_ARE_TILTED,
    SENTENCES_CAN_LEAVE,
    SENTENCES_EVERYTHING_CLOSED,
    SENTENCES_ROUTINE,
    SENTENCES_ROUTINE_BY_NAME,
    SENTENCES_STILL_ON,
    SENTENCES_TILTED_WINDOWS,
)
from custom_components.hus.matching import by_speech
from custom_components.hus.models import HusRoutine
from homeassistant.components.conversation import ConversationResult, async_converse
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    entity_registry as er,
    floor_registry as fr,
    intent,
)
from homeassistant.setup import async_setup_component

from .conftest import (
    API,
    BEDTIME_DONE,
    BEDTIME_RUNNING,
    BEDTIME_STUCK,
    HOUSE_CLOSED,
    HOUSE_DISCONNECTED,
    LAST_RUN,
    LEAVING,
    OTHER_INFO,
    OTHER_URL,
    WASHER,
    check,
    house,
    lock,
    make_entry,
    make_other_entry,
    mock_standard_endpoints,
    opening,
    refresh,
    requests,
    routine,
    routines,
    setup_entry,
    silent,
)

pytestmark = pytest.mark.usefixtures("disable_sse")

OPEN_DE = (
    "Garagentor ist offen. Fenster Ida ist gekippt. Garagentür ist nicht abgeschlossen. "
    "Fenster Bad meldet sich nicht."
)
OPEN_EN = (
    "Garagentor is open. Fenster Ida is tilted. Garagentür is not locked. "
    "Fenster Bad does not report."
)
STUCK_DE = "Nein. Bei Ins Bett gehen hat nicht geklappt: Garagentor zu. Es fehlt noch: Flur aus (Decke Flur)."
STUCK_EN = (
    "No. This did not work in Ins Bett gehen: Garagentor zu. Still to come: Flur aus (Decke Flur)."
)


@pytest.fixture(autouse=True)
async def conversation(hass: HomeAssistant) -> None:
    """Set up the built-in conversation agent."""
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})


async def converse(hass: HomeAssistant, text: str, language: str = "de") -> ConversationResult:
    """Say something to Assist."""
    return await async_converse(hass, text, None, Context(), language=language)


async def say(hass: HomeAssistant, text: str, language: str = "de") -> str:
    """Say something to Assist and return what it answers."""
    result = await converse(hass, text, language)
    return str(result.response.speech["plain"]["speech"]).strip()


async def is_answered(hass: HomeAssistant, text: str, language: str = "de") -> bool:
    """Return whether anybody has an answer to a question."""
    result = await converse(hass, text, language)
    return result.response.response_type is not intent.IntentResponseType.ERROR


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Ist alles zu?", "de"),
        ("Ist wirklich alles zu?", "de"),
        ("Ist im Haus alles abgeschlossen?", "de"),
        ("Ist noch etwas offen?", "de"),
        ("Ist noch irgendwo was offen?", "de"),
        ("Steht noch etwas offen?", "de"),
        ("Ist etwas gekippt?", "de"),
        ("Was steht noch offen?", "de"),
        ("Is everything closed?", "en"),
        ("Is everything closed and locked at home?", "en"),
        ("Is anything still open?", "en"),
        ("Is there anything left open in the house?", "en"),
        ("Is something unlocked?", "en"),
    ],
)
async def test_what_is_open(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    text: str,
    language: str,
) -> None:
    """Test the question works in many words, and is answered in its language."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    assert await say(hass, text, language) == (OPEN_DE if language == "de" else OPEN_EN)


@pytest.mark.parametrize(
    ("payload", "german", "english"),
    [
        (HOUSE_CLOSED, "Alles ist zu und abgeschlossen.", "Everything is closed and locked."),
        # Without locks, or with one that is open, it says no more than that
        (house(locks=()), "Alles ist zu.", "Everything is closed."),
        (
            house(locks=(lock("Garagentür", "offen"), lock("Haustür", "offen"))),
            "Alles ist zu. Garagentür und Haustür sind nicht abgeschlossen.",
            "Everything is closed. Garagentür and Haustür are not locked.",
        ),
        (
            house(locks=(lock("Garagentür", None),)),
            "Alles ist zu. Ob Garagentür abgeschlossen ist, weiß Hus nicht.",
            "Everything is closed. Hus does not know whether Garagentür is locked.",
        ),
        # The bolt is out, but the door stands open, and somebody has hidden its contact
        (
            {**HOUSE_CLOSED, "abgeschlossen": False},
            "Eine Tür mit Schloss steht offen.",
            "A door with a lock is open.",
        ),
        # Never a yes if something does not report
        (
            house(not_reporting=(silent("Fenster Bad", "fenster"), silent("Decke Garage"))),
            "Ob alles zu ist, weiß Hus nicht sicher. Fenster Bad meldet sich nicht.",
            "Hus is not sure whether everything is closed. Fenster Bad does not report.",
        ),
        # A gate with a remote control that Home Assistant only sends to
        (
            house(uncertain=(silent("Hoftor", "tor"),)),
            "Ob alles zu ist, weiß Hus nicht sicher. Hoftor meldet sich nicht.",
            "Hus is not sure whether everything is closed. Hoftor does not report.",
        ),
        # The verdict of Hus counts, not what could be concluded from the names
        ({**HOUSE_CLOSED, "abgeschlossen": None}, "Alles ist zu.", "Everything is closed."),
        (
            {**HOUSE_CLOSED, "alles_zu": None},
            "Ob alles zu ist, weiß Hus nicht sicher.",
            "Hus is not sure whether everything is closed.",
        ),
        (
            house(*(opening(f"Fenster {number}", "gekippt") for number in range(1, 9))),
            "Fenster 1, Fenster 2, Fenster 3, Fenster 4, Fenster 5 und 3 weitere sind gekippt.",
            "Fenster 1, Fenster 2, Fenster 3, Fenster 4, Fenster 5 and 3 more are tilted.",
        ),
        # What Hus knew before says nothing about now
        (
            {**HOUSE_CLOSED, "stand": "getrennt"},
            "Hus ist gerade nicht mit Home Assistant verbunden und weiß es deshalb nicht.",
            "Hus is not connected to Home Assistant right now, so it does not know.",
        ),
    ],
)
async def test_answers_about_the_house(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    payload: dict[str, Any],
    german: str,
    english: str,
) -> None:
    """Test the answer claims exactly what Hus knows."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=payload)
    assert await say(hass, "Ist alles zu?") == german
    assert await say(hass, "Is anything still open?", "en") == english


async def test_the_answer_is_not_a_minute_old(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test Hus is asked at the moment somebody wants to know."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=HOUSE_CLOSED)
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock)
    assert await say(hass, "Ist alles zu?") == OPEN_DE
    assert len(requests(aioclient_mock, "GET", "/haus")) == 1


@pytest.mark.parametrize(
    ("answer", "german", "english"),
    [
        (
            {"exc": aiohttp.ClientError("down")},
            "Hus antwortet gerade nicht.",
            "Hus does not answer right now.",
        ),
        (
            {"status": 401, "json": {"fehler": "Nein"}},
            "Hus nimmt den Schlüssel von Home Assistant nicht mehr an.",
            "Hus no longer accepts the key of Home Assistant.",
        ),
    ],
)
async def test_no_all_clear_without_an_answer(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    answer: dict[str, Any],
    german: str,
    english: str,
) -> None:
    """Test nobody hears that everything is fine because it was a while ago."""
    await setup_entry(
        hass,
        aioclient_mock,
        mock_config_entry,
        haus=HOUSE_CLOSED,
        ablaeufe=routines(BEDTIME_DONE),
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/haus", **answer)
    assert await say(hass, "Ist alles zu?") == german
    assert await say(hass, "Is everything closed?", "en") == english
    assert await say(hass, "Hat Ins Bett gehen geklappt?") == german


async def test_two_houses(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Test everything is only closed if it is in both houses."""

    def _answer(first: dict[str, Any], second: dict[str, Any] | None) -> None:
        aioclient_mock.clear_requests()
        mock_standard_endpoints(aioclient_mock, haus=first)
        if second is not None:
            mock_standard_endpoints(
                aioclient_mock, base_url=OTHER_URL, info=OTHER_INFO, haus=second
            )
        else:
            aioclient_mock.get(f"{OTHER_URL}/api/v1/haus", exc=aiohttp.ClientError("down"))

    _answer(HOUSE_CLOSED, HOUSE_CLOSED)
    first, second = make_entry(), make_other_entry()
    first.add_to_hass(hass)
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert await say(hass, "Ist alles zu?") == "Alles ist zu und abgeschlossen."

    _answer(HOUSE_CLOSED, house(opening("Terrassentür", kind="terrasse")))
    assert await say(hass, "Ist alles zu?") == "Terrassentür ist offen."

    # What is known is worth telling, but it is not everything
    _answer(house(opening("Garagentor", kind="tor")), None)
    assert await say(hass, "Ist alles zu?") == "Garagentor ist offen. Hus antwortet gerade nicht."
    _answer(HOUSE_CLOSED, None)
    assert await say(hass, "Ist alles zu?") == (
        "Ob alles zu ist, weiß Hus nicht sicher. Hus antwortet gerade nicht."
    )


@pytest.mark.parametrize(
    ("text", "language", "answer"),
    [
        ("Hat Ins Bett gehen geklappt?", "de", STUCK_DE),
        ("Hat ins Bett gehen funktioniert?", "de", STUCK_DE),
        # The title it has in Hus works as well
        ("Hat Gute Nacht geklappt?", "de", STUCK_DE),
        ("Hat der Ablauf Ins Bett gehen geklappt?", "de", STUCK_DE),
        ("Hat der Ablauf Bett gehen geklappt?", "de", STUCK_DE),
        ("Did Ins Bett gehen work?", "en", STUCK_EN),
        ("Has Ins Bett gehen worked?", "en", STUCK_EN),
        ("Did the routine Gute Nacht succeed?", "en", STUCK_EN),
    ],
)
async def test_did_it_work(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    text: str,
    language: str,
    answer: str,
) -> None:
    """Test a routine is known by its name, and the answer says what is wrong."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    assert await say(hass, text, language) == answer


def last_run(**changes: Any) -> dict[str, Any]:
    """Return a routine at rest that has run before."""
    return routine("gute-nacht", "Ins Bett gehen", zuletzt={**LAST_RUN, **changes})


@pytest.mark.parametrize(
    ("payload", "german", "english"),
    [
        (BEDTIME_DONE, "Ja, Ins Bett gehen hat geklappt.", "Yes, Ins Bett gehen worked."),
        (
            BEDTIME_RUNNING,
            "Ins Bett gehen läuft noch. Es fehlt noch: Garagentor zu und Flur aus (Decke Flur).",
            "Ins Bett gehen is still running. "
            "Still to come: Garagentor zu and Flur aus (Decke Flur).",
        ),
        (
            {**BEDTIME_DONE, "stand": "laeuft"},
            "Ins Bett gehen läuft noch.",
            "Ins Bett gehen is still running.",
        ),
        # Not closed and not reporting are two different things
        (
            routine(
                "gute-nacht",
                "Ins Bett gehen",
                "haengt",
                punkte=[
                    check("Garagentor zu", "haengt", "Garagentor", is_silent=True),
                    check("Lichter aus", "haengt", "Esstisch", "Decke", is_silent=True),
                ],
            ),
            "Nein. Bei Ins Bett gehen hat nicht geklappt: Garagentor zu (meldet sich nicht) und "
            "Lichter aus (Esstisch, Decke, nicht alle melden sich).",
            "No. This did not work in Ins Bett gehen: Garagentor zu (does not report) and "
            "Lichter aus (Esstisch, Decke, not all of them report).",
        ),
        (
            last_run(),
            "Ins Bett gehen läuft gerade nicht. "
            "Beim letzten Mal, gestern um 21:55 Uhr, hat es geklappt.",
            "Ins Bett gehen is not running right now. Last time, yesterday at 9:55 PM, it worked.",
        ),
        (
            last_run(gestartet_am="2026-12-21T23:05:00.000Z"),
            "Ins Bett gehen läuft gerade nicht. "
            "Beim letzten Mal, heute um 00:05 Uhr, hat es geklappt.",
            "Ins Bett gehen is not running right now. Last time, today at 12:05 AM, it worked.",
        ),
        (
            last_run(
                stand="haengt", gestartet_am="2026-12-19T11:00:00.000Z", haengt=["Garagentor zu"]
            ),
            "Ins Bett gehen läuft gerade nicht. "
            "Beim letzten Mal, am 19. Dezember um 12:00 Uhr, hat nicht geklappt: Garagentor zu.",
            "Ins Bett gehen is not running right now. "
            "Last time, on December 19 at 12:00 PM, this did not work: Garagentor zu.",
        ),
        # Hus should say what is stuck, but it is no reason to fail if it does not
        (
            routine("gute-nacht", "Ins Bett gehen", "haengt"),
            "Nein, bei Ins Bett gehen hat nicht alles geklappt.",
            "No, not everything worked in Ins Bett gehen.",
        ),
        (
            last_run(stand="haengt"),
            "Ins Bett gehen läuft gerade nicht. "
            "Beim letzten Mal, gestern um 21:55 Uhr, hat nicht alles geklappt.",
            "Ins Bett gehen is not running right now. "
            "Last time, yesterday at 9:55 PM, not everything worked.",
        ),
        (
            last_run(gestartet_am=None),
            "Ins Bett gehen läuft gerade nicht. Beim letzten Mal hat es geklappt.",
            "Ins Bett gehen is not running right now. Last time it worked.",
        ),
        (
            last_run(gestartet_am="irgendwann", stand="abgebrochen"),
            "Ins Bett gehen läuft gerade nicht, und vom letzten Mal weiß Hus nichts.",
            "Ins Bett gehen is not running right now, and Hus knows nothing about the last time.",
        ),
        (
            routine("gute-nacht", "Ins Bett gehen"),
            "Ins Bett gehen läuft gerade nicht, und vom letzten Mal weiß Hus nichts.",
            "Ins Bett gehen is not running right now, and Hus knows nothing about the last time.",
        ),
    ],
)
async def test_answers_about_a_routine(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    payload: dict[str, Any],
    german: str,
    english: str,
) -> None:
    """Test the answer fits how the routine is going, or how it went."""
    freezer.move_to("2026-12-22T08:00:00+00:00")
    await setup_entry(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(payload))
    assert await say(hass, "Hat Ins Bett gehen geklappt?") == german
    assert await say(hass, "Did Ins Bett gehen work?", "en") == english


async def test_it_is_clear_which_routine_is_meant(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test Assist asks back if two have the same name, and says if there is none."""
    second = {**routine("nacht-2", "Gute Nacht"), "titel": None}
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_STUCK, second)
    )
    assert await say(hass, "Hat Gute Nacht geklappt?") == (
        "Welchen Ablauf meinst du: Ins Bett gehen oder Gute Nacht?"
    )
    assert await say(hass, "Did the routine Gute Nacht work?", "en") == (
        "Which routine do you mean: Ins Bett gehen or Gute Nacht?"
    )
    assert await say(hass, "Hat der Ablauf Rasen mähen geklappt?") == (
        "Ich finde in Hus keinen Ablauf „Rasen mähen“."
    )


async def test_other_questions_of_this_kind_are_left_alone(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test a question about something else can still be answered by somebody else."""
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    for text in ("Hat das Backup geklappt?", "Hat das geklappt?", "Hat alles geklappt?"):
        assert not await is_answered(hass, text)


async def test_sentences_follow_the_routines(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test Assist knows new and renamed routines at once, and forgets the others."""
    await setup_entry(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(LEAVING))
    assert not await is_answered(hass, "Hat Ins Bett gehen geklappt?")

    names = ("Gute-Nacht (Ida)", "🌙", "Haus [zu] {jetzt} | <sofort>; bitte!")
    odd = [routine(f"r{number}", name, "fertig") for number, name in enumerate(names)]
    await refresh(hass, aioclient_mock, mock_config_entry, ablaeufe=routines(BEDTIME_DONE, *odd))
    assert await say(hass, "Hat Ins Bett gehen geklappt?") == "Ja, Ins Bett gehen hat geklappt."
    assert not await is_answered(hass, "Hat Aus dem Haus geklappt?")
    # Nobody pronounces what is special about these names
    for text in ("Hat Gute Nacht Ida geklappt?", "Hat Gute-Nacht Ida geklappt?"):
        assert await say(hass, text) == "Ja, Gute-Nacht (Ida) hat geklappt."
    assert await say(hass, "Hat Haus zu jetzt sofort bitte geklappt?") == (
        f"Ja, {names[2]} hat geklappt."
    )


async def test_sentences_disappear_with_the_last_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test sentences are registered once, and only while Hus is set up."""
    first, second = make_entry(), make_other_entry()
    second.add_to_hass(hass)
    mock_standard_endpoints(
        aioclient_mock,
        base_url=OTHER_URL,
        info=OTHER_INFO,
        haus=HOUSE_CLOSED,
        ablaeufe=routines(LEAVING),
    )
    await setup_entry(hass, aioclient_mock, first, ablaeufe=routines(BEDTIME_DONE))
    assert first.state is second.state
    bedtime = "Hat Ins Bett gehen geklappt?"
    assert await say(hass, bedtime) == "Ja, Ins Bett gehen hat geklappt."

    assert await hass.config_entries.async_unload(first.entry_id)
    assert await say(hass, "Ist alles zu?") == "Alles ist zu und abgeschlossen."
    assert not await is_answered(hass, bedtime)
    assert await hass.config_entries.async_unload(second.entry_id)
    assert not await is_answered(hass, "Ist alles zu?")

    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert await say(hass, "Ist alles zu?") == OPEN_DE
    assert await say(hass, bedtime) == "Ja, Ins Bett gehen hat geklappt."


async def test_setup_without_assist(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test Hus works in a Home Assistant without the conversation integration."""
    hass.config.components.remove("conversation")
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    hass.config.components.add("conversation")
    assert not await is_answered(hass, "Hat Ins Bett gehen geklappt?")


async def test_intents(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    """Test custom sentences and other agents can use the same intents."""

    async def _handle(
        intent_type: str, slots: dict[str, Any] | None = None, language: str = "de"
    ) -> tuple[str, intent.IntentResponseType, intent.IntentResponseErrorCode | None]:
        response = await intent.async_handle(hass, "test", intent_type, slots, language=language)
        speech = response.speech["plain"]["speech"]
        return speech, response.response_type, response.error_code

    async def _worked(name: str) -> tuple[Any, ...]:
        return await _handle(INTENT_DID_ROUTINE_WORK, {"routine": {"value": name}})

    # Hus has to be known to Home Assistant for the intents to exist
    await setup_entry(hass, aioclient_mock, mock_config_entry)
    query, error = intent.IntentResponseType.QUERY_ANSWER, intent.IntentResponseType.ERROR
    codes = intent.IntentResponseErrorCode
    assert await _handle(INTENT_IS_EVERYTHING_CLOSED) == (OPEN_DE, query, None)
    assert await _handle(INTENT_IS_EVERYTHING_CLOSED, language="en") == (OPEN_EN, query, None)
    assert await _worked("Ins Bett gehen") == (STUCK_DE, query, None)
    assert (await _worked("das Bett"))[1:] == (query, None)
    assert (await _worked("Rasen mähen"))[1:] == (error, codes.NO_VALID_TARGETS)
    with pytest.raises(intent.InvalidSlotInfo):
        await _worked(" ")

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    away = "Hus antwortet gerade nicht."
    assert await _handle(INTENT_IS_EVERYTHING_CLOSED) == (away, query, None)
    assert await _worked("Ins Bett gehen") == (away, error, codes.FAILED_TO_HANDLE)


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        # The exact name wins over others that contain the same words
        ("Ins Bett gehen", [1]),
        ("ins bett gehen!", [1]),
        ("Gute Nacht", [1]),
        ("Ida ins Bett", [2]),
        ("Ablauf für das Bett", [1, 2]),
        ("the routine for Bett", [1, 2]),
        ("Betten", []),
        ("der Ablauf", []),
        ("", []),
    ],
)
def test_matching(spoken: str, expected: list[int]) -> None:
    """Test which routines someone may have meant."""
    known = [
        HusRoutine.from_dict({**routine("1", "Ins Bett gehen"), "titel": "Gute Nacht"}),
        HusRoutine.from_dict(routine("2", "Ida ins Bett bringen")),
        HusRoutine.from_dict(routine("3", "Aus dem Haus")),
    ]
    assert [int(item.id) for item in by_speech(known, spoken)] == expected


# The questions Home Assistant answers on its own must go on working. Sentences of an
# integration come first, so none of them may be one it already understands.

NAMES = ("Fenster Ida", "Haustür", "Garagentor", "Rollladen Küche", "Esstisch")


def our_sentences(language: str) -> list[str]:
    """Return the sentence templates of a language with the name of a routine."""
    return [
        sentence.replace("{name}", "ins bett gehen")
        for group in (
            SENTENCES_EVERYTHING_CLOSED,
            SENTENCES_ROUTINE,
            SENTENCES_ROUTINE_BY_NAME,
            SENTENCES_CAN_LEAVE,
            SENTENCES_STILL_ON,
            SENTENCES_TILTED_WINDOWS,
        )
        for sentence in group[language]
    ]


def slot_list(name: str, *values: str) -> TextSlotList:
    """Return the values a placeholder in a sentence can have."""
    return TextSlotList.from_strings(values, name=name)


def examples(sentence: str) -> list[str]:
    """Return everything people can say to match a sentence of ours."""
    lists: dict[str, SlotList] = {"routine": slot_list("routine", "Ins Bett gehen")}
    return list(sample_sentence(parse_sentence(sentence), lists))


def built_in_sentences(language: str) -> Iterator[str]:
    """Return a few hundred examples of every sentence Home Assistant understands."""
    data = get_intents(language)
    assert data is not None
    intents = Intents.from_dict(data)
    home = {
        **intents.slot_lists,
        "name": slot_list("name", *NAMES),
        "area": slot_list("area", "Küche", "Garage"),
        "floor": slot_list("floor", "Erdgeschoss"),
        "zone": slot_list("zone", "zu Hause"),
    }
    for group in intents.intents.values():
        for block in group.data:
            wildcards = {name: slot_list(name, "Milch") for name in block.wildcard_list_names}
            for sentence in block.sentences:
                yield from islice(
                    sample_sentence(
                        sentence,
                        {**home, **block.slot_lists, **wildcards},
                        {**intents.expansion_rules, **block.expansion_rules},
                        language=language,
                        expand_ranges=False,
                    ),
                    200,
                )


@pytest.mark.parametrize("language", ["de", "en"])
def test_no_built_in_sentence_is_covered(language: str) -> None:
    """Test the real sentences of Home Assistant do not end up at Hus."""
    block = {"data": [{"sentences": our_sentences(language)}]}
    ours = Intents.from_dict({"language": language, "intents": {"Hus": block}})
    ours.slot_lists["routine"] = WildcardSlotList("routine")
    # The test itself has to work
    for text in (text for sentence in our_sentences(language) for text in examples(sentence)):
        assert next(iter(recognize_all(text, ours)), None), text

    tried = 0
    for text in built_in_sentences(language):
        assert next(iter(recognize_all(text, ours)), None) is None, text
        tried += 1
    assert tried > 50_000


@pytest.fixture
async def home(
    hass: HomeAssistant,
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
    floor_registry: fr.FloorRegistry,
) -> None:
    """Furnish a house whose devices Assist knows."""
    floor = floor_registry.async_create("Erdgeschoss")
    kitchen = area_registry.async_get_or_create("Küche")
    area_registry.async_update(kitchen.id, floor_id=floor.floor_id)
    for domain, name, device_class, state in (
        ("binary_sensor", "Fenster Ida", "window", "off"),
        ("binary_sensor", "Haustür", "door", "off"),
        ("cover", "Garagentor", "garage", "open"),
        ("cover", "Rollladen Küche", "shutter", "closed"),
        ("light", "Esstisch", None, "on"),
        ("lock", "Garagentür", None, "locked"),
        ("script", "Ins Bett gehen", None, "off"),
    ):
        entry = entity_registry.async_get_or_create(
            domain, "demo", name, original_name=name, suggested_object_id=name
        )
        entity_registry.async_update_entity(entry.entity_id, area_id=kitchen.id)
        async_expose_entity(hass, "conversation", entry.entity_id, True)
        attributes = {"friendly_name": name, "device_class": device_class}
        hass.states.async_set(entry.entity_id, state, attributes)


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize(
    ("language", "sentence"),
    [(language, sentence) for language in ("de", "en") for sentence in our_sentences(language)],
)
async def test_home_assistant_could_not_answer_our_questions(
    hass: HomeAssistant, language: str, sentence: str
) -> None:
    """Test Home Assistant without Hus has no answer to anything we understand."""
    for text in examples(sentence):
        assert not await is_answered(hass, text, language), text


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize(
    ("text", "language", "answer"),
    [
        # Assist understands this one although it looks like a question for Hus
        ("Sind alle Türen und Fenster zu?", "de", "Ja"),
        ("Sind alle Fenster geschlossen?", "de", "Ja"),
        ("Ist die Haustür zu?", "de", "Ja"),
        ("Ist das Garagentor offen?", "de", "Ja"),
        ("Ist die Garagentür abgeschlossen?", "de", "Ja"),
        ("Are all doors closed?", "en", "Yes"),
        ("Is the Garagentor open?", "en", "Yes"),
    ],
)
async def test_questions_for_home_assistant_still_reach_it(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    text: str,
    language: str,
    answer: str,
) -> None:
    """Test Hus does not change the answers people are used to."""
    assert await say(hass, text, language) == answer
    await setup_entry(hass, aioclient_mock, mock_config_entry, haus=HOUSE_DISCONNECTED)
    assert await say(hass, text, language) == answer


async def test_machine_assist(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2030-01-02T12:00:00Z")
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, haus={**HOUSE_CLOSED, "maschinen": [WASHER]}
    )
    entity = "sensor.hus_willi_finish_time"
    question = "Wann ist die Waschmaschine fertig?"
    async_expose_entity(hass, "conversation", entity, False)
    assert "Willi" not in await say(hass, question)
    async_expose_entity(hass, "conversation", entity, True)
    assert "ungefähr" in await say(hass, question)
    assert "around" in await say(hass, "When will Willi finish?", "en")
    second = {**WASHER, "id": "washer-2", "raum": "Bad", "laeuft": False, "fertig_um": None}
    await refresh(
        hass,
        aioclient_mock,
        mock_config_entry,
        haus={**HOUSE_CLOSED, "maschinen": [WASHER, second]},
    )
    other = "sensor.hus_willi_finish_time_2"
    async_expose_entity(hass, "conversation", other, False)
    assert "Bad" not in await say(hass, question)
    async_expose_entity(hass, "conversation", other, True)
    answer = await say(hass, question)
    assert "Keller" in answer
    assert "Bad" in answer
    assert "läuft gerade nicht" in await say(hass, "Wann ist Willi im Bad fertig?")


async def test_machine_intent_access(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2030-01-01T22:00:00Z")
    machine = {**WASHER, "art": "trockner", "raum": None, "ungefaehr": False}
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, haus={**HOUSE_CLOSED, "maschinen": [machine]}
    )
    entity = "sensor.hus_willi_finish_time"
    user = MockUser().add_to_hass(hass)

    async def ask(assistant: str | None = None) -> intent.IntentResponse:
        return await intent.async_handle(
            hass,
            "test",
            INTENT_MACHINE_FINISH,
            {"machine": {"value": "dryer"}},
            context=Context(user_id=user.id),
            assistant=assistant,
            language="en",
        )

    async_expose_entity(hass, "conversation", entity, True)
    user.mock_policy({})
    assert (await ask()).error_code == intent.IntentResponseErrorCode.NO_VALID_TARGETS
    user.mock_policy({"entities": True})
    async_expose_entity(hass, "other", entity, False)
    assert (await ask("other")).error_code == intent.IntentResponseErrorCode.NO_VALID_TARGETS
    assert (await ask()).speech["plain"]["speech"] == "Willi should finish tomorrow at 2:45 PM."
    aioclient_mock.clear_requests()
    mock_standard_endpoints(aioclient_mock, haus=HOUSE_DISCONNECTED)
    assert (await ask()).error_code == intent.IntentResponseErrorCode.FAILED_TO_HANDLE


@pytest.mark.parametrize(
    ("running", "finish", "expected"),
    [
        (None, None, "ob Willi läuft"),
        (True, None, "weiß noch nicht"),
        (True, "2030-01-01T12:00:00Z", "weiß noch nicht"),
        (True, "2030-01-02T13:45:00Z", "heute um 14:45 Uhr"),
    ],
)
async def test_dishwasher_assist(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    running: bool | None,
    finish: str | None,
    expected: str,
) -> None:
    freezer.move_to("2030-01-02T12:00:00Z")
    machine = {
        **WASHER,
        "art": "spuelmaschine",
        "laeuft": running,
        "fertig_um": finish,
        "ungefaehr": False,
    }
    await setup_entry(
        hass, aioclient_mock, mock_config_entry, haus={**HOUSE_CLOSED, "maschinen": [machine]}
    )
    async_expose_entity(hass, "conversation", "sensor.hus_willi_finish_time", True)
    assert expected in await say(hass, "Wann ist die Spülmaschine fertig?")


async def test_new_assist_questions(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_config_entry: MockConfigEntry
) -> None:
    await setup_entry(
        hass,
        aioclient_mock,
        mock_config_entry,
        haus=house(
            opening("Dachfenster", "gekippt"),
            lights=("Leselampe",),
            maschinen=[{**WASHER, "fertig_um": None}],
            uncertain=(silent("Hoftor", "tor"),),
        ),
    )
    for entity in (
        "sensor.hus_lights_on",
        "binary_sensor.hus_willi_running",
        "sensor.hus_tilted_windows",
        "binary_sensor.hus_house_ready_to_leave",
    ):
        async_expose_entity(hass, "conversation", entity, True)
    for question, language in (("Was ist noch an?", "de"), ("What's still on?", "en")):
        answer = await say(hass, question, language)
        assert "Leselampe" in answer
        assert "Willi" in answer
    assert "Dachfenster" in await say(hass, "Welche Fenster sind gekippt?")
    assert "Dachfenster" in await say(hass, "Which windows are tilted?", "en")
    for question, language in (
        ("Kann ich das Haus verlassen?", "de"),
        ("Can I leave the house?", "en"),
    ):
        answer = await say(hass, question, language)
        assert "Dachfenster" in answer
        assert "Hoftor" in answer

    async_expose_entity(hass, "conversation", "binary_sensor.hus_willi_running", False)
    assert "Willi" not in await say(hass, "Was ist noch an?")
    async_expose_entity(hass, "conversation", "sensor.hus_tilted_windows", False)
    assert "Dachfenster" not in await say(hass, "Welche Fenster sind gekippt?")

    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_CLOSED)
    assert (await say(hass, "Can I leave the house?", "en")).startswith("Yes")
    await refresh(
        hass, aioclient_mock, mock_config_entry, haus=house(locks=(lock("Haustür", None),))
    )
    missing_lock = await say(hass, "Can I leave the house?", "en")
    assert not missing_lock.startswith("Yes")
    assert "Haustür" in missing_lock
    await refresh(hass, aioclient_mock, mock_config_entry, haus=HOUSE_DISCONNECTED)
    assert "not connected" in await say(hass, "Can I leave the house?", "en")


@pytest.mark.parametrize(
    ("intent_type", "name", "entities"),
    [
        (INTENT_CAN_LEAVE_HOUSE, "Dachfenster", ["binary_sensor.hus_house_ready_to_leave"]),
        (INTENT_WHICH_WINDOWS_ARE_TILTED, "Dachfenster", ["sensor.hus_tilted_windows"]),
        (
            INTENT_WHAT_IS_STILL_ON,
            "Leselampe",
            ["sensor.hus_lights_on", "binary_sensor.hus_willi_running"],
        ),
    ],
)
async def test_house_question_read_permissions(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    intent_type: str,
    name: str,
    entities: list[str],
) -> None:
    await setup_entry(
        hass,
        aioclient_mock,
        mock_config_entry,
        haus=house(opening("Dachfenster", "gekippt"), lights=("Leselampe",), maschinen=[WASHER]),
    )
    user = MockUser().add_to_hass(hass)
    for entity in entities:
        async_expose_entity(hass, "conversation", entity, True)
        async_expose_entity(hass, "other", entity, False)

    async def ask(assistant: str = "conversation") -> str:
        response = await intent.async_handle(
            hass,
            "test",
            intent_type,
            None,
            context=Context(user_id=user.id),
            assistant=assistant,
            language="en",
        )
        return str(response.speech["plain"]["speech"])

    user.mock_policy({})
    assert name not in await ask()
    user.mock_policy({"entities": True})
    assert name not in await ask("other")
    assert name in await ask()
