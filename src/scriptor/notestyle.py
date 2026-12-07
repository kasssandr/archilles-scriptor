"""Where a volume sets its note numbers against the punctuation, and where a
setting of it should (spec §4.1, ``note_style``; §4.3).

Three conventions are known by name:

* ``after`` -- the number follows the punctuation and a closing quotation
  mark: ``the end.⁵`` (English practice, Chicago);
* ``before`` -- it precedes them: ``la fin⁵.``, ``« la fin⁵ »`` (French
  practice);
* ``german`` -- both: before the punctuation where the note concerns the last
  word, after it where it concerns the sentence. Which of the two a note is,
  only its content says; nothing here guesses it.

A volume's own convention is measured, never declared: the reflow counts its
anchors on either side of the punctuation (``measure``) and names the
convention they follow (``classify``). The master carries the name in its
metadata block, and a translation keeps that block, so the convention of the
original travels with it.

A setting keeps the original's convention unless the language it is set in
forbids it (``resolve``): a German volume set in English moves its notes
behind the punctuation, a French one set in German stays as it is, since
German allows both and which note concerns the sentence cannot be told from
outside. ``convert`` moves an anchor over the punctuation that stands right
beside it, and touches nothing else.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from scriptor.languages import NOT_ATTESTED

STYLES = ("after", "before", "german")

# The norm of a language's typesetting, for every language of the catalogue
# (languages.py; tests/test_notestyle.py holds the two together). ``either``
# is a language whose own authorities allow both sides: Spanish (the RAE's
# Ortografía names a "French" and an "English" system and leaves the choice
# to the publisher), Italian (no one rule: Einaudi and most university
# presses set before, Ca' Foscari and others after). German allows both by
# what the note concerns, and so does Dutch (Team Taaladvies, Vlaanderen,
# "Voetnootcijfer (positie)": before the period for the last word, after it
# for the sentence). Portuguese sets after (ABNT NBR 10520, Brazil; for
# Portugal no rule was found). Latin has no typesetting of its own: an
# edition follows its publisher's language, so there is no norm to set, and
# a setting in Latin keeps the original's convention.
NORMS = {"de": "german", "en": "after", "fr": "before", "it": "either",
         "es": "either", "pt": "after", "nl": "german", "ru": "before",
         "la": NOT_ATTESTED}

# What a norm allows.
_ALLOWS = {"after": {"after"}, "before": {"before"},
           "german": set(STYLES), "either": set(STYLES)}

# What a setting may be asked for.
CHOICES = ("auto", "original", "target", "after", "before")

# A volume needs this many anchors beside punctuation before its convention
# is named; with fewer, the count says nothing.
MIN_ANCHORS = 20
# Shares of the anchors beside punctuation that stand before it: at most the
# first is ``after`` (a few misread places), at least the second ``before``;
# between them the volume does both, the German way.
AFTER_MAX = 0.1
BEFORE_MIN = 0.8

_REF = r"\[\^(?P<id>\d+)\](?!:)"
_REFS = r"\[\^\d+\](?:[ \t]*\[\^\d+\])*"
_PUNCT = ".,;:!?…"
# Quotation marks that may close: which one closes depends on the language,
# so a mark counts as closing only where a space or the line's end follows.
_QUOTES = "”»«“\"’"
_SPACES = "   "

_MEASURE = re.compile(rf"(?P<prev>\S?)[{_SPACES}]*{_REF}"
                      rf"(?P<next>[{_SPACES}]*[{re.escape(_PUNCT + _QUOTES)}]+(?=\s|$))?",
                      re.MULTILINE)

# An anchor (or a run of them) right before punctuation or a closing quote,
# after a word: a definition opening its line is not one.
_TO_AFTER = re.compile(
    rf"(?<=\S)[ \t]*(?P<refs>{_REFS})"
    rf"(?P<run>(?:[{_SPACES}]*[{re.escape(_PUNCT + _QUOTES)}])+)(?=\s|$)",
    re.MULTILINE)
# Punctuation or a closing quote right after a word, then an anchor. A French
# space before ; : ! ? » belongs to the run it opens.
_TO_BEFORE = re.compile(
    rf"(?<=[^\s\]])(?P<run>(?:[{re.escape(_PUNCT + _QUOTES)}]|[{_SPACES}](?=[;:!?»]))+)"
    rf"[ \t]*(?P<refs>{_REFS})(?P<rest>[ \t]*\S?)",
    re.MULTILINE)


@dataclass
class Count:
    after: int = 0       # behind punctuation or a closing quote
    before: int = 0      # in front of it
    word: int = 0        # beside neither

    @property
    def beside(self) -> int:
        return self.after + self.before


def measure(text: str, skip: set[int] | frozenset = frozenset()) -> Count:
    """Count the anchors of ``text`` by where they stand to the punctuation.
    ``skip`` are anchors the producer set, not the print (hanging references,
    spec §4.3): they say nothing about the volume."""
    count = Count()
    for m in _MEASURE.finditer(text):
        if int(m.group("id")) in skip:
            continue
        prev = m.group("prev")
        if prev and prev in _PUNCT + _QUOTES:
            count.after += 1
        elif m.group("next"):
            count.before += 1
        elif prev and prev != "]":
            count.word += 1
    return count


def classify(count: Count) -> str | None:
    """The name of the convention ``count`` shows, or None where it is too
    small to show one."""
    if count.beside < MIN_ANCHORS:
        return None
    share = count.before / count.beside
    if share <= AFTER_MAX:
        return "after"
    if share >= BEFORE_MIN:
        return "before"
    return "german"


def describe(count: Count) -> str | None:
    """The ``note_style`` line of the metadata block: the name first, which is
    what a consumer reads, then the count it was taken from."""
    style = classify(count)
    if style is None:
        return None
    return (f"{style} ({count.after} after punctuation, {count.before} before, "
            f"{count.word} beside a word)")


def declared(metadata: dict) -> str | None:
    """The convention a metadata block names, if it names a known one."""
    value = str(metadata.get("note_style") or "").split(" ", 1)[0].strip().lower()
    return value if value in STYLES else None


def resolve(choice: str, original: str | None, lang: str | None,
            translation: bool) -> str | None:
    """The convention a setting converts to, or None to leave the anchors where
    they stand.

    ``auto``: an untranslated volume keeps its own; a translation keeps the
    original's unless the norm of ``lang`` forbids it. ``original`` keeps the
    anchors as they stand, ``target`` sets the norm of ``lang`` (where it has
    one that decides), ``after`` and ``before`` set that convention.
    """
    if choice not in CHOICES:
        raise ValueError(f"unknown note style {choice!r} (known: {', '.join(CHOICES)})")
    if choice in ("after", "before"):
        return choice
    norm = NORMS.get((lang or "").split("-")[0].lower()) or None
    if choice == "target":
        return norm if norm in ("after", "before") else None
    if choice == "original" or not translation or norm is None or original is None:
        return None
    return None if original in _ALLOWS[norm] else norm


def report(style: dict | None) -> list[str]:
    """The line a setting's report gives: which convention it set, and the
    original's, where it moved the notes."""
    if not style or not style.get("set"):
        return []
    was = style.get("original")
    return [f"Note numbers set {style['set']} the punctuation"
            + (f" (the original sets them {was})" if was else "")]


# --- the form of the number -------------------------------------------------
# How a volume prints its note numbers: raised, "¹", or raised and closed by
# a bracket, "¹)" -- the older German form, at the foot as "1)" too. Measured
# from the notes the reflow accepted, by the shape their numbers open with at
# the foot ("1)", "1.", "1"): the shape of the marker in the text is not kept,
# and the foot is where the form shows plainly. A symbol series (* † ‡),
# which starts again on every page, is a matter of the typesetting's pages
# and is not offered here.
FORMS = ("superscript", "parenthesis")
FORM_CHOICES = ("auto", "superscript", "parenthesis")
# Shares of the notes set "1)": at least the first is the bracket form, at
# most the second the plain one; between them the volume names none.
PARENTHESIS_MIN = 0.8
PARENTHESIS_MAX = 0.1
# The shapes as footnotes._shape_kind numbers them.
BRACKET, PERIOD, BARE = 0, 1, 2


def classify_form(shapes) -> str | None:
    """The form a count of note shapes ({shape kind: notes}) shows, or None
    where it is too small or mixed to show one."""
    total = sum(shapes.values())
    if total < MIN_ANCHORS:
        return None
    share = shapes.get(BRACKET, 0) / total
    if share >= PARENTHESIS_MIN:
        return "parenthesis"
    if share <= PARENTHESIS_MAX:
        return "superscript"
    return None


def describe_form(shapes) -> str | None:
    """The ``note_form`` line of the metadata block: the name, then the count."""
    form = classify_form(shapes)
    if form is None:
        return None
    return (f'{form} ({shapes.get(BRACKET, 0)} of {sum(shapes.values())} notes '
            f'numbered "1)")')


def declared_form(metadata: dict) -> str | None:
    """The form a metadata block names, if it names a known one."""
    value = str(metadata.get("note_form") or "").split(" ", 1)[0].strip().lower()
    return value if value in FORMS else None


def resolve_form(choice: str, original: str | None) -> str:
    """The form a setting prints: ``auto`` the original's, raised where the
    master names none; the others that form."""
    if choice not in FORM_CHOICES:
        raise ValueError(f"unknown note form {choice!r} (known: {', '.join(FORM_CHOICES)})")
    if choice == "auto":
        return original or "superscript"
    return choice


def printed_form(number: str, form: str) -> str:
    """A note's printed number in ``form``: "5" or "5)"."""
    return f"{number})" if form == "parenthesis" else number


def report_form(form: dict | None) -> list[str]:
    """The report's line where the setting prints the bracket form, or departs
    from the original's."""
    if not form:
        return []
    was, set_ = form.get("original"), form.get("set")
    if set_ == "parenthesis" or (was and was != set_):
        return [f"Note numbers printed {'¹)' if set_ == 'parenthesis' else '¹'}"
                + (f" (the original prints {'¹)' if was == 'parenthesis' else '¹'})"
                   if was and was != set_ else "")]
    return []


def convert(text: str, style: str | None) -> str:
    """``text`` with every anchor that stands beside punctuation moved to the
    side ``style`` sets it on. Anchors beside no punctuation, and definitions,
    stay as they are; so does a period followed by a small letter, which ends
    an abbreviation and not a sentence."""
    if style == "after":
        return _TO_AFTER.sub(lambda m: f"{m.group('run')} {m.group('refs')}", text)
    if style == "before":
        def move(m: re.Match) -> str:
            rest = m.group("rest")
            if m.group("run").startswith(".") and rest.strip()[:1].islower():
                return m.group(0)
            return f" {m.group('refs')}{m.group('run')}{rest}"
        return _TO_BEFORE.sub(move, text)
    return text
