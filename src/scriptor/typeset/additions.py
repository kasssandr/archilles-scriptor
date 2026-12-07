"""Enrichments: what is added to a text beyond what its author wrote, each in
brackets behind the place it concerns and opened by a label and a colon
(spec §4.9). The study version of a text carries them, the reading version
leaves them out.

Two kinds:

* the translation of a passage in a third language, ``[Transl.: “…”]``, as
  Translatio's template writes it. Its label is one of ``LABELS`` and always
  known.
* a corrigendum or an addendum: the reading of the print where the text is
  corrected (``[1912: makedonischen]``), what a later edition adds or corrects
  (``[Engl. Ausg.: …]``), an author's addendum set where it belongs
  (``[Nachtrag S. 120: …]``). An author sets brackets too, so these labels are
  never guessed: the document declares them in its ``enrichments`` field, and a
  label stands for every one that begins with it ("Nachtrag" for "Nachtrag
  S. 120").

A setting says where they go (``MODES``). ``notes`` gives them a series of
notes of their own, lettered a, b, c through the volume and from a again after
z (``letter``), so that what the author wrote and what was added stay apart at
a glance; ``inline`` leaves them in the text as the master has them; ``none``
leaves them out. With ``notes`` a short one stays in the text, where a note
would interrupt more than it helps: up to ``SHORT`` words of the passage a
translation translates, or of the enrichment itself where there is no passage
to tell; so does one that is a block of its own, such as a line a later edition
adds to a list. Inside a note an enrichment stays where it is, since a note
cannot carry notes.

The master is not changed; this is a way of setting it.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import NamedTuple

# The word that introduces a translation, in the languages Translatio writes
# (translatio/template.py, LABELS).
LABELS = ("Transl.", "Übers.", "Trad.", "Vert.", "Tłum.", "Překl.", "Пер.", "תרגום")

# The metadata field (spec §4.1) that declares a document's other labels,
# separated by semicolons: ``enrichments: Engl. Ausg.; 1912; Nachtrag``.
FIELD = "enrichments"

# A phrase of at most this many words keeps its enrichment in the text.
SHORT = 4

MODES = ("notes", "inline", "none")


class Found(NamedTuple):
    start: int          # the opening bracket
    content: int        # what follows the label's colon
    end: int            # after the closing bracket
    translation: bool   # a translation, not a corrigendum or addendum


def kinds(meta: dict, lang: str) -> str:
    """What a setting's enrichments are, in words for its colophon:
    translations, corrigenda, or both; '' where the text carries none."""
    e = meta.get("enrichments") or {}
    names = {"de": ("Übersetzungen", "Korrigenda"), "en": ("translations", "corrigenda")}
    tr, other = names["de" if lang == "de" else "en"]
    words = [w for w, n in ((tr, e.get("translations")), (other, e.get("other"))) if n]
    return (" und " if lang == "de" else " and ").join(words)


def declared(metadata: dict | None) -> tuple[str, ...]:
    """The labels a document declares in its ``enrichments`` field."""
    value = (metadata or {}).get(FIELD) or ""
    return tuple(dict.fromkeys(s.strip() for s in value.split(";") if s.strip()))


@lru_cache(maxsize=32)
def _opening(labels: tuple[str, ...]) -> re.Pattern:
    own = ""
    if labels:
        # A declared label, then whatever else the label says ("S. 120"),
        # never a bracket, a colon or a line break.
        alts = "|".join(re.escape(lb) for lb in sorted(labels, key=len, reverse=True))
        own = r"|(?:" + alts + r")(?!\w)[^\[\]:\n]*"
    return re.compile(r"\[(?:(?P<tr>" + "|".join(re.escape(lb) for lb in LABELS) + r")"
                      + own + r"):[ \t]*")

_WORD = re.compile(r"\w+")
_SCRIPT_TAIL = re.compile(r"[Ͱ-Ͽἀ-῿֐-׿][Ͱ-Ͽἀ-῿֐-׿̀-ͯ\s'’·,.;:/־]*$")
# A closing quotation mark and the marks that may open it.
_QUOTES = {"»": "«", "«": "»", "“": "„", "”": "“„", "\"": "\"", "’": "‘‚", "‘": "‚"}


def find(text: str, labels: tuple[str, ...] = ()) -> list[Found]:
    """Every enrichment in ``text``: the translations, and the others whose
    label begins with one of ``labels``. The brackets inside one
    (``[verderbt]``) are its own. One whose bracket does not close on this
    line is none."""
    out = []
    pos = 0
    opening = _opening(tuple(labels))
    while m := opening.search(text, pos):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            if text[i] == "\\":
                i += 2
                continue
            depth += {"[": 1, "]": -1}.get(text[i], 0)
            i += 1
        if depth:
            break
        out.append(Found(m.start(), m.end(), i, m.group("tr") is not None))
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


def short(before: str, content: str, translation: bool = True) -> bool:
    """Does the enrichment stay in the text? A translation is measured by the
    passage it translates where that can be told; a corrigendum or addendum
    concerns no passage of that kind and is measured by its own words."""
    words = passage_words(before) if translation else None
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
