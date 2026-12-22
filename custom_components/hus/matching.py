"""Find routines by name."""

from collections.abc import Iterable
import re

from .models import HusRoutine

_NOT_A_WORD = re.compile(r"[^\w]+")

# Words around the name of a routine when speaking, like "the routine for going to bed"
_FILLER_WORDS: frozenset[str] = frozenset(
    {
        # German
        *("der", "die", "das", "den", "dem", "ein", "eine", "am", "an", "bei", "beim"),
        *("für", "im", "in", "mit", "zu", "zum", "zur", "ablauf", "mein", "unser"),
        # English
        *("a", "at", "for", "in", "of", "on", "the", "to", "with", "my", "our", "routine"),
    }
)


def normalize(text: str) -> str:
    """Return text in lower case with single spaces and without punctuation."""
    return _NOT_A_WORD.sub(" ", text.casefold()).strip()


def by_id_or_name(routines: Iterable[HusRoutine], wanted: str) -> list[HusRoutine]:
    """Return the routine with this ID, or all with exactly this name.

    Case and punctuation of the name do not matter.
    """
    routines = list(routines)
    if matches := [routine for routine in routines if routine.id == wanted.strip()]:
        return matches
    name = normalize(wanted)
    return [routine for routine in routines if normalize(routine.name) == name]


def by_speech(routines: Iterable[HusRoutine], spoken: str) -> list[HusRoutine]:
    """Return the routines someone may have meant.

    That is every routine with this name or title, or else every routine whose name and
    title contain all the words that were said.
    """
    routines = list(routines)
    name = normalize(spoken)
    if matches := [
        routine for routine in routines if name in map(normalize, spoken_names(routine))
    ]:
        return matches
    words = set(name.split()) - _FILLER_WORDS
    if not words:
        return []
    return [
        routine
        for routine in routines
        if words <= set(normalize(" ".join(spoken_names(routine))).split())
    ]


def spoken_names(routine: HusRoutine) -> list[str]:
    """Return what people call a routine: its name, and the title it has in Hus."""
    return [name for name in (routine.name, routine.titel) if name]
