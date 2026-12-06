"""The page image as a witness for footnote markers the text layer lost.

An orphan (``confidence.py``) is a footnote whose definition survived and whose
marker did not: between two markers that were found, the text layer shows no
glyph that could be the missing one. Often it shows nothing because the
digitiser read the small raised number as ``®``, ``°`` or ``’``, or dropped it.
The page image still has it -- a small mark above the line, at a word end.

This module reads that mark from a second reading of the page (``extract/
ocr_backend.read_page`` with glyph boxes), stored beside the page models in
``<pages>/image/``. The reflow reads those files like every other input, so the
same pages give the same result tomorrow; nothing here calls an engine.

Three steps, each a measurement or a count, never a guess about the text:

1. **Where.** In the body lines of the page (set in the page's body size, so the
   notes, set smaller, are not searched), a glyph that ends well above the line's
   baseline and is no taller than one and a half x-heights is a raised mark.
   Hyphens and thin quotes stand high too and are left out. Whatever character
   the engine read there is kept as read, never trusted as a digit.
2. **Which.** The marks, in reading order, are paired with the page's note
   numbers in order -- the definitions at the foot of the page, as the text
   layer read them, without gaps. Anchors fix the pairing: a mark the engine
   read as that very number (a raised ``!`` is a 1), or a word the text layer
   itself shows with that number behind it. Half a reading leans (``®8`` is a
   number ending in 8). Between two anchors the marks are counted; where the
   count of marks and of numbers between them agrees, the pairing is
   ``counted``, otherwise ``unsure``. A mark read as its own number is ``read``.
3. **Where in the text.** A pairing becomes a candidate only where the word in
   front of the mark can be found in the gap between the two markers the text
   layer did find: once, or once with more of its neighbours agreeing than
   anywhere else. A number of the text ("in 613.") must have every neighbour
   the image shows. Where the text layer glued digits to that word ("613.93"),
   they are the mark misread: the same number confirms the pairing as ``read``
   and the marker replaces them; another number rules the pairing out.

``read`` places the marker without asking: the engine read the number, raised,
at a word end, between the markers before and after it, in the page's own
sequence. ``counted`` and ``unsure`` are offered in the decision file like any
candidate. On two scanned volumes (December 2026), checked against an
independent second engine, a pairing fixed by an anchor was right 216 times in
226, ``counted`` 28 times in 37, and ``unsure`` 3 times in 16 -- which is what
the names say. Every marker placed as ``read`` in a test volume was checked
against the printed page.
"""

from __future__ import annotations

import json
import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from scriptor.page import Line, SourcePage, loads

IMAGE_DIR = "image"
# The answers of a vision model, beside the readings (extract/ask.py).
ASKED_FILE = "asked.json"

# A raised mark ends this many x-heights above the baseline ...
RAISED_LIFT = 0.4
# ... and is no taller than this many x-heights (a superscript digit is about one).
RAISED_MAX_HEIGHT = 1.5
# A thin quote is narrower than this share of the x-height; a digit is not.
THIN = 0.35
# A body line is set in at least this share of the page's body size.
BODY_SHARE = 0.9

_DASHES = set("-‐‑–—¬")
_QUOTES = set("'’‘\"“”„`´")

# A raised 1 is read as "!" more often than not ("!9" for 19, "!!" for 11). A
# real exclamation mark is never small and raised, so there it is a 1.
RAISED_DIGITS = str.maketrans({"!": "1", "|": "1"})
# What a text layer glues to a word where the image shows the mark is read with
# the same eyes: "lus,ii8" is 118. Only the forms of a 1; a tail that still
# holds a letter after this is no number.
GLUED_DIGITS = str.maketrans({"!": "1", "|": "1", "i": "1", "l": "1", "I": "1"})

CONFIDENCE = {"read": 0.9, "agreed": 0.9, "counted": 0.6, "asked": 0.6, "unsure": 0.3}
REASON = "page-image-"
# Placed without a decision: the engine read the number itself, or the engine's
# pairing and the model's answer name the same place.
PLACED = (REASON + "read", REASON + "agreed")


def load(src_dir: str | Path) -> dict[int, SourcePage]:
    """The second readings of a page directory, by physical page."""
    folder = Path(src_dir) / IMAGE_DIR
    if not folder.is_dir():
        return {}
    pages = {}
    for path in sorted(folder.glob("[0-9]" * 8 + ".json")):  # not asked.json
        page = loads(path.read_text(encoding="utf-8"))
        pages[page.index] = page
    return pages


def load_asked(src_dir: str | Path) -> dict[int, list[Placement]]:
    """What a vision model said about the pages it was shown, by physical page.
    Only answers that name a word; how sure the model was is not asked."""
    path = Path(src_dir) / IMAGE_DIR / ASKED_FILE
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[int, list[Placement]] = {}
    for a in data.get("answers", []):
        if a.get("word"):
            out.setdefault(int(a["page"]), []).append(Placement(
                int(a["note"]), a["word"], a.get("before", ""), a.get("after", ""),
                str(a["note"]), "asked"))
    return out


def fold(word: str) -> str:
    """A word as two readings can agree on it: letters and digits only, no
    accents, no case. "Byzantium.*©" and "Byzantium." fold alike; so do "613."
    and "613"."""
    decomposed = unicodedata.normalize("NFKD", word)
    return "".join(c for c in decomposed if c.isalnum()).casefold()


def number_of(read: str) -> int | None:
    """The number a raised mark reads as, if it reads as one."""
    digits = read.translate(RAISED_DIGITS)
    return int(digits) if digits.isdigit() else None


def agrees(read: str, num: int) -> bool | None:
    """Half a reading still says something: "®8" is some number ending in 8,
    "!®" one starting with 1. True or False where at least one digit was read
    and the glyph count matches the number's length; None where it says nothing."""
    pattern = read.translate(RAISED_DIGITS)
    digits = str(num)
    if len(pattern) != len(digits) or not any(c.isdigit() for c in pattern):
        return None
    return all(not p.isdigit() or p == d for p, d in zip(pattern, digits))


# ----------------------------------------------------------------------
# 1. Where: raised marks on the image
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class Mark:
    after: str      # the word the mark is set behind, as the engine read it
    before: str     # the word in front of that one ("" at the start of a line)
    following: str  # the word after the mark ("" at the end of a line)
    read: str       # what the engine read the mark as


def _body_size(lines: list[Line]) -> float | None:
    sizes: dict[float, int] = {}
    for ln in lines:
        if ln.size is not None:
            sizes[ln.size] = sizes.get(ln.size, 0) + len(ln.text)
    return max(sizes.items(), key=lambda kv: (kv[1], kv[0]))[0] if sizes else None


def _word_glyphs(line: Line) -> list[tuple[str, list]]:
    """Each span (a word) with the glyphs whose centre falls inside it."""
    out = []
    for span in line.spans:
        if span.box is None:
            continue
        inside = [g for g in line.glyphs
                  if span.box.x0 - 0.5 <= (g.box.x0 + g.box.x1) / 2 <= span.box.x1 + 0.5]
        out.append((span.text.strip(), inside))
    return out


def raised_marks(page: SourcePage) -> list[Mark]:
    """The raised marks in the body lines of a page, in reading order."""
    body = _body_size(page.lines)
    marks: list[Mark] = []
    for line in page.lines:
        if not line.glyphs or len(line.glyphs) < 8:
            continue
        if body is not None and line.size is not None and line.size < BODY_SHARE * body:
            continue  # notes, captions: set smaller than the text
        base = statistics.median(g.box.y1 for g in line.glyphs)
        small = [g.box.y1 - g.box.y0 for g in line.glyphs if g.char.isalpha() and g.char.islower()]
        if not small:
            continue
        x_height = statistics.median(small)
        words = _word_glyphs(line)
        for wi, (word, glyphs) in enumerate(words):
            run = []
            for g in glyphs:
                lifted = g.box.y1 < base - RAISED_LIFT * x_height
                short = (g.box.y1 - g.box.y0) < RAISED_MAX_HEIGHT * x_height
                thin = g.char in _QUOTES and (g.box.x1 - g.box.x0) < THIN * x_height
                if lifted and short and g.char not in _DASHES and not thin:
                    run.append(g)
                elif run:
                    break
            if not run:
                continue
            k = glyphs.index(run[0])
            following = words[wi + 1][0] if wi + 1 < len(words) else ""
            read = "".join(g.char for g in run)
            if k == 0:
                # A word that is nothing but the mark: it belongs to the word before.
                if len(run) == len(glyphs) and wi > 0:
                    marks.append(Mark(words[wi - 1][0],
                                      words[wi - 2][0] if wi > 1 else "", following, read))
                continue  # otherwise a raised initial or an opening quote
            after = "".join(g.char for g in glyphs[:k])
            if all(c in _QUOTES for c in read) and after[-1:].isalpha():
                continue  # "Jonas’ description": an apostrophe, not a mark
            marks.append(Mark(after, words[wi - 1][0] if wi > 0 else "", following, read))
    return marks


# ----------------------------------------------------------------------
# 2. Which: pairing marks with the page's note numbers
# ----------------------------------------------------------------------

def _near(read: int, num: int) -> bool:
    """One digit misread: '23' for 93. Neither for nor against."""
    a, b = str(read), str(num)
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def layer_number_after(layer_text: str, word: str) -> int | None:
    """The number the text layer shows right behind ``word``, if exactly one.
    Only behind a word of letters: behind a number, the digits run together."""
    key = fold(word)[-6:]
    if len(key) < 2 or not key.isalpha():
        return None
    found = set()
    for m in re.finditer(r"(\S+?)[^\w\s]{0,4}(\d{1,3})(?!\d)", layer_text):
        if fold(m.group(1)).endswith(key):
            found.add(int(m.group(2)))
    return found.pop() if len(found) == 1 else None


@dataclass(frozen=True)
class Placement:
    num: int
    after: str
    before: str
    following: str
    read: str
    sure: str       # "read" | "counted" | "unsure"


def _gain(mark: Mark, layer: int | None, num: int) -> int:
    """What a mark and the text layer say for pairing ``mark`` with ``num``."""
    own = number_of(mark.read)
    if own == num or layer == num:
        return 3                        # an anchor
    if layer is not None:
        if str(num).startswith(str(layer)) or str(num).endswith(str(layer)):
            return 1                    # part of it: "Caesars.4" for 43
        return -3                       # the text layer shows another number here
    if own is not None:
        return 0 if _near(own, num) else -1   # one digit misread says nothing
    return 1 if agrees(mark.read, num) else 0


def pair(marks: list[Mark], nums: list[int], layer_text: str = "") -> list[Placement]:
    """Monotone pairing of marks with note numbers, best by anchors.

    A mark read as a number of the page, or standing behind a word the text
    layer shows with that number, is an anchor; half a reading leans; a digit
    misread once counts neither way; skipping a mark or a number costs.
    Dynamic programming, so the result is the same on every run.
    """
    if not marks or not nums:
        return []
    # Kept where it names a number of another page, too: then the mark is
    # that note's, not one of these.
    layer = [layer_number_after(layer_text, m.after) if layer_text else None for m in marks]
    K, N = len(marks), len(nums)
    NEG = float("-inf")
    best = [[NEG] * (N + 1) for _ in range(K + 1)]
    back: list[list[tuple | None]] = [[None] * (N + 1) for _ in range(K + 1)]
    best[0][0] = 0
    for k in range(K + 1):
        for j in range(N + 1):
            here = best[k][j]
            if here == NEG:
                continue
            steps = []
            if k < K and j < N:
                steps.append((k + 1, j + 1, _gain(marks[k], layer[k], nums[j]), "pair"))
            if k < K:
                steps.append((k + 1, j, -2, "mark"))
            if j < N:
                steps.append((k, j + 1, -2, "number"))
            for nk, nj, gain, what in steps:
                if here + gain > best[nk][nj]:
                    best[nk][nj] = here + gain
                    back[nk][nj] = (k, j, what)
    pairs: dict[int, int] = {}
    k, j = K, N
    while back[k][j] is not None:
        pk, pj, what = back[k][j]
        if what == "pair":
            pairs[nums[pj]] = pk
        k, j = pk, pj
    fixed = {n: k for n, k in pairs.items() if _gain(marks[k], layer[k], n) == 3}
    anchors = [(-1, nums[0] - 1)] + sorted((k, n) for n, k in fixed.items()) + [(K, nums[-1] + 1)]
    out = []
    for n, k in sorted(pairs.items()):
        if n in fixed:
            # Read only where the engine itself read the digit; an anchor from
            # the text layer fixes the pairing but did not read this mark.
            sure = "read" if number_of(marks[k].read) == n else "counted"
        else:
            lo = max(a for a in anchors if a[0] < k)
            hi = min(a for a in anchors if a[0] > k)
            sure = "counted" if hi[0] - lo[0] == hi[1] - lo[1] else "unsure"
        m = marks[k]
        out.append(Placement(n, m.after, m.before, m.following, m.read, sure))
    return out


# ----------------------------------------------------------------------
# 3. Where in the text: candidates for the confidence layer
# ----------------------------------------------------------------------

_TOKEN_RE = re.compile(r"\S+")
_TRAIL = set(".,;:!?)»“”\"’'")


def _reach(folded: str, key: str, *, joined: bool) -> int | None:
    """How many folded characters of a token the word ``key`` takes up, where
    the token is that word with at most three characters glued on; with
    ``joined``, the word may also end a longer word of letters."""
    starts = [0]
    if joined and len(key) >= 3:
        starts = [p for p in range(len(folded) - len(key) + 1)
                  if folded.startswith(key, p) and (p == 0 or folded[:p].isalpha())] or [0]
    for p in starts:
        if folded.startswith(key, p) and len(folded) - p - len(key) <= 3:
            return p + len(key)
    return None


def _edits(a: str, b: str) -> int:
    """Levenshtein distance, for short words."""
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def _near_reach(folded: str, key: str) -> int | None:
    """Like ``_reach``, for a word the layer misread by at most two
    characters: how much of the token it takes up, or None."""
    best = None
    for length in range(max(1, len(key) - 2), len(key) + 3):
        if length > len(folded) or len(folded) - length > 3:
            continue
        d = _edits(key, folded[:length])
        if d <= 2 and (best is None or d < best[0]):
            best = (d, length)
    return best[1] if best else None


def _cut(tok: str, length: int) -> int:
    """The offset in ``tok`` behind its first ``length`` folded characters and
    the punctuation that closes them -- where a marker behind that word goes."""
    cut, seen = 0, 0
    while cut < len(tok) and seen < length:
        seen += len(fold(tok[cut]))
        cut += 1
    while cut < len(tok) and tok[cut] in _TRAIL:
        cut += 1
    return cut


def _inside_word(tok: str, length: int) -> bool:
    """A cut between two letters: "ov|er". A marker never stands there."""
    cut = _cut(tok, length)
    return 0 < cut < len(tok) and tok[cut - 1].isalpha() and tok[cut].isalpha()


@dataclass
class ImageWitness:
    """The placements of every page that was read from its image, and those a
    vision model gave when it was asked (``asked``; ``extract/ask.py``)."""

    placements: dict[int, list[Placement]] = field(default_factory=dict)
    asked: dict[int, list[Placement]] = field(default_factory=dict)

    @classmethod
    def build(cls, images: dict[int, SourcePage],
              pages: dict[int, tuple[list[int], str]],
              asked: dict[int, list[Placement]] | None = None) -> "ImageWitness":
        """``pages`` maps a physical page to (its note numbers, its layer text)."""
        out: dict[int, list[Placement]] = {}
        for index, image in sorted(images.items()):
            nums, layer_text = pages.get(index, ([], ""))
            if not nums:
                continue
            seq = list(range(min(nums), max(nums) + 1))
            placed = pair(raised_marks(image), seq, layer_text)
            if placed:
                out[index] = placed
        return cls(out, dict(asked or {}))

    def candidates(self, interval: str, base_offset: int, num: int):
        """Where in ``interval`` the page image puts marker ``num``.

        Each witness -- the engine's reading of the page, the model's answer --
        gives at most one place, and none where its word cannot be found once.
        Where both give the same place it is ``agreed``; where they differ both
        are offered as ``unsure``.
        """
        from scriptor.reflow.confidence import Candidate, _mask_markers

        masked = _mask_markers(interval)
        tokens = [(m.start(), m.end(), m.group()) for m in _TOKEN_RE.finditer(masked)]
        folded = [fold(tok) for _s, _e, tok in tokens]
        places = []
        for source in (self.placements, self.asked):
            found = _locate([p for ps in source.values() for p in ps if p.num == num],
                            tokens, folded, num)
            # nowhere, or on two pages at once: this witness says nothing
            places.append(found[0] if len(found) == 1 else None)
        engine, model = places
        if engine and model:
            if engine[1] == model[1]:
                places = [(engine[0], engine[1], engine[2], "agreed")]
            else:
                places = [(p[0], p[1], p[2], "unsure") for p in places]
        out = []
        for placed, (start, _end, tok), length, sure in (p for p in places if p):
            cut = _cut(tok, length)
            # What the text layer set where the mark is -- "21" glued to "575.",
            # "^", "®", "ii8" -- is the mark misread, and the marker replaces it,
            # as a glyph candidate is replaced. Never a letter that is not read
            # as part of a number: that could be text.
            tail = tok[cut:]
            end = cut + len(tail) if tail and len(tail) <= 3 and (
                placed.sure == "asked"
                or not any(c.isalpha() for c in tail)
                or tail.translate(GLUED_DIGITS).isdigit()) else cut
            shown = "".join(c for c in placed.read if c not in "]:") or "?"
            out.append(Candidate(char="", confidence=CONFIDENCE[sure],
                                 reason=REASON + sure,
                                 span=(base_offset + start + cut, base_offset + start + end),
                                 shown=shown))
        return out

    def __bool__(self) -> bool:
        return bool(self.placements or self.asked)


def _locate(placements: list[Placement], tokens: list[tuple[int, int, str]],
            folded: list[str], num: int) -> list[tuple]:
    """Where each placement's word stands in the gap: (placement, token, reach,
    how sure), for each placement that can be found once."""
    found = []
    for placed in placements:
        key = fold(placed.after)
        if len(key) < 2:
            continue
        # The token begins with the word; up to three characters more are
        # the misread mark itself, glued on ("regime.S", "613.19"). A word
        # that opens its line on the image may be the end of a word divided
        # there, which the text joins again ("titu-" + "lus," = "titulus,").
        reach = {i: _reach(f, key, joined=not placed.before) for i, f in enumerate(folded)}
        # A model names the printed word whole, so what the layer adds to it
        # is the mark misread ("urnam" for "urna¹⁹⁶"); the engine's word may be
        # a fragment ("ov" of "over"), and is never cut inside.
        whole = placed.sure == "asked"
        hits = [i for i, r in reach.items()
                if r is not None and (whole or not _inside_word(tokens[i][2], r))]
        if not hits and whole and len(key) >= 6 and key.isalpha():
            # The layer misread the word itself ("dementia" for "clementia"):
            # a near spelling, held to a neighbour below.
            reach = {i: _near_reach(f, key) for i, f in enumerate(folded)}
            hits = [i for i, r in reach.items() if r is not None]
            fuzzy = True
        else:
            fuzzy = False
        prev = fold(placed.before)[-5:]
        nxt = fold(placed.following)[:5]

        def left(i):
            return bool(prev) and i > 0 and folded[i - 1].endswith(prev)

        def right(i):
            return bool(nxt) and i + 1 < len(folded) and folded[i + 1].startswith(nxt)

        # A word recurs ("in Augustine we find" / "clearly Augustine."), so a
        # neighbour must agree as well; a number ("in 613.") needs every
        # neighbour the image shows (at a line's end there is none). Where
        # the word stands more than once, the place where more of them agree
        # wins; a tie says nothing.
        # Where no neighbour is known (a model may not name them), a word that
        # stands once is enough; a number, or a near spelling, never is.
        alone = len(hits) == 1 and not key.isdigit() and not fuzzy

        def agreed(i):
            sides = [ok(i) for want, ok in ((prev, left), (nxt, right)) if want]
            if not sides:
                return 1 if alone else 0
            if not (all(sides) if key.isdigit() else any(sides)):
                return 0
            return sum(sides)

        scores = {i: agreed(i) for i in hits}
        top = max(scores.values(), default=0)
        hits = [i for i, s in scores.items() if s and s == top]
        if len(hits) != 1:
            continue
        sure = placed.sure
        tok = tokens[hits[0]][2]
        glued = tok[_cut(tok, reach[hits[0]]):].translate(GLUED_DIGITS)
        if glued.isdigit():
            # The text layer read a number where the image shows the mark:
            # the same number is as good as read; part of it (a digit lost,
            # "2" for 26) changes nothing; another number means the mark is
            # not this note's.
            whole = str(num)
            if glued == whole:
                sure = "agreed" if sure == "asked" else "read"
            elif not (whole.startswith(glued) or whole.endswith(glued)):
                continue
        found.append((placed, tokens[hits[0]], reach[hits[0]], sure))
    return found
