"""Translations added to a text: ``[Übers.: „…“]`` behind a passage in a third
language, as Translatio's template and the reading version of a master write
them.

A setting gives them a series of notes of their own, lettered a, b, c through
the volume and from a again after z (``letter``), so that what the author wrote and
what was added stay apart at a glance. A short phrase keeps its translation in
brackets in the text, where a note would interrupt more than it helps: up to
``SHORT`` words of the passage translated, or of the translation where the
passage cannot be told. Inside a note the addition stays where it is, since a
note cannot carry notes.

The master is not changed; this is a way of setting it.
"""
from __future__ import annotations

import re

# The word that introduces a translation, in the languages Translatio writes
# (translatio/template.py, LABELS).
LABELS = ("Übers.", "Transl.", "Trad.", "Vert.", "Tłum.", "Překl.", "Пер.", "תרגום")
_OPEN = re.compile(r"\[(?:" + "|".join(re.escape(lb) for lb in LABELS) + r"):[ \t]*")

# A phrase of at most this many words keeps its translation in the text.
SHORT = 4

MODES = ("notes", "inline")

_WORD = re.compile(r"\w+")
_SCRIPT_TAIL = re.compile(r"[Ͱ-Ͽἀ-῿֐-׿][Ͱ-Ͽἀ-῿֐-׿̀-ͯ\s'’·,.;:/־]*$")
# A closing quotation mark and the marks that may open it.
_QUOTES = {"»": "«", "«": "»", "“": "„", "”": "“„", "\"": "\"", "’": "‘‚", "‘": "‚"}


def find(text: str) -> list[tuple[int, int, int]]:
    """Every addition in ``text`` as (start, start of its content, end); the
    brackets inside it (``[verderbt]``) are its own. An addition whose bracket
    does not close on this line is none."""
    out = []
    pos = 0
    while m := _OPEN.search(text, pos):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            if text[i] == "\\":
                i += 2
                continue
            depth += {"[": 1, "]": -1}.get(text[i], 0)
            i += 1
        if depth:
            break
        out.append((m.start(), m.end(), i))
        pos = i
    return out


def passage_words(before: str) -> int | None:
    """The words of the passage an addition translates: the italics, the
    quotation or the run of Greek or Hebrew it follows. None where none of
    them ends right before it."""
    s = before.rstrip()
    if not s:
        return None
    last = s[-1]
    if last in "*_":
        start = s.rfind(last, 0, len(s) - 1)
        return len(_WORD.findall(s[start + 1:-1])) if start >= 0 else None
    if last in _QUOTES:
        start = max(s.rfind(q, 0, len(s) - 1) for q in _QUOTES[last])
        return len(_WORD.findall(s[start + 1:-1])) if start >= 0 else None
    if m := _SCRIPT_TAIL.search(s):
        return len(_WORD.findall(m.group(0)))
    return None


def short(before: str, content: str) -> bool:
    """Does the addition stay in the text?"""
    words = passage_words(before)
    if words is None:
        words = len(_WORD.findall(content))
    return words <= SHORT


# The letters a series is counted in: the Latin alphabet without accents,
# the same everywhere, and for a Russian text the Russian one, without the
# letters that do not begin a word or are easily confused (ё й ъ ы ь).
ALPHABETS = {
    "latin": "abcdefghijklmnopqrstuvwxyz",
    "ru": "абвгдежзиклмнопрстуфхцчшщэюя",
}


def letter(n: int, lang: str | None = None) -> str:
    """The mark of the ``n``-th addition (from 1): through the volume, and
    after the last letter from the first again. A reader finds the note by its
    place, not by its letter; a letter counted on is the one that never makes
    the reader wonder why it starts again."""
    alphabet = ALPHABETS.get((lang or "").split("-")[0].lower(), ALPHABETS["latin"])
    return alphabet[(n - 1) % len(alphabet)]
