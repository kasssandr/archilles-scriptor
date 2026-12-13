"""``scriptor typeset``: a prepared document set again as a PDF, page for page.

Every printed page of the original keeps its address. In the ``page_for_page``
profile each page of the original is set on a page of its own; where a page needs more
room -- a translation runs longer than its original -- it runs on to a second
page, and the two are labelled ``50a`` and ``50b`` instead of pushing the
rest of the volume out of step. In the ``tablet`` profile each page of the original is
set on two pages in larger type, ``a`` on the left and ``b`` on the right of a
tablet held sideways; a page that needs more takes four, never three, so that
``a`` stays left. In the ``parallel`` profile (a parallel text, in German a
*Synopse*) each page of the original is set on a
page for the screen, read beside the original's page, never printed. Where it
needs more room than the original's, it has two forms (``OVERRUNS``): the
``extended`` page runs as long as it needs, exactly one page for every page of
the original; the ``extra`` page has the size of the original's and runs on to an
extra page, ``50a`` and ``50b``, beside which the original's page stands
again. Given the original's PDF (``original``), the parallel text becomes one file
of spreads: the original's page on the left, the translation's on the right,
for any PDF viewer that shows two pages at a time, offline.

Every setting carries in its document information which page of the
original's PDF each of its pages stands for (``ScriptorOriginalPages``;
``ScriptorSourcePages`` in a setting made before December 2026), where the
pagination sidecar knows it, so that a reader can show the two side by side.

The size of the type is chosen once for the whole volume, never page by page:
a page set tighter than its neighbours shows when one leafs through. The
report counts the pages that ran over, which is the measure for choosing the
size. In the ``reference`` profile a page that runs over also turns every
page after it from recto to verso, out of step with the source; there the
size goes on down, as far as the profile's floor allows, until no page runs
over, and only where that cannot be reached is a share of a/b pages taken.

Requires the optional dependencies ``typst`` and ``pypdf``
(``pip install archilles-scriptor[pdf]``).
"""
from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from scriptor.typeset import colophon
from scriptor.typeset.model import document_model

TEMPLATE = Path(__file__).with_name("template.typ")

# Sizes in millimetres and points. The page-for-page page is a scholarly octavo;
# the tablet page is half of a tablet held sideways (two of them side by side
# make 3:2), with even margins because a/b pages have no binding.
PROFILES: dict[str, dict] = {
    "page_for_page": {
        "per_page": 1, "width": 150, "height": 225,
        "top": 20, "bottom": 24, "inside": 22, "outside": 18,
        "size": 10.5, "min_size": 9.0, "note": 8.5, "folio": 8.5,
        "leading": 0.58, "indent": 1.2, "parity": True, "running_heads": True,
    },
    "tablet": {
        "per_page": 2, "width": 120, "height": 160,
        "top": 12, "bottom": 16, "inside": 12, "outside": 12,
        "size": 11.5, "min_size": 10.0, "note": 9.5, "folio": 8.5,
        "leading": 0.62, "indent": 1.2, "running_heads": True,
    },
    # Half a tablet held sideways, beside the original; the height follows
    # the page's text, so the size need not be fitted.
    "parallel": {
        "per_page": 1, "width": 120, "height": None, "auto_height": True, "sided": False,
        "top": 10, "bottom": 12, "inside": 10, "outside": 10,
        "size": 11.5, "min_size": 11.5, "note": 9.5, "folio": 8.5,
        "leading": 0.62, "indent": 1.2,
        # The extra page: the size of the original's page (or, without the
        # original, a page half as high again as wide), and a size of type
        # fitted as the tablet's is, so that few pages need one.
        "extra": {"min_size": 10.0, "ratio": 1.5},
    },
}
# The profiles' names until 2026-12, still understood.
ALIASES = {"reference": "page_for_page", "synopse": "parallel"}
# The forms of a parallel-text page that needs more room than the original's.
OVERRUNS = ("extended", "extra")
FONTS = ["Libertinus Serif", "New Computer Modern"]
FONT_DIR = Path(__file__).with_name("fonts")

# The design of a setting: ``ornamented`` as a book is set, with centred
# heads in spaced small capitals, the opening words of a chapter in small
# capitals and a vignette at the end; ``plain`` as a journal sets an essay,
# with heads flush left in semibold and nothing added. Without a choice an
# essay (a text of one chapter at most) is set plain and a book ornamented.
DESIGNS = ("ornamented", "plain")

# The typefaces, each with polytonic Greek and Cyrillic of its own and Hebrew
# from Noto Serif Hebrew; all under the SIL Open Font License, carried in
# ``fonts/`` but Libertinus, which Typst brings. ``scale`` evens out their
# sizes on the body: EB Garamond is small on it, Noto Serif large.
FONT_SETS: dict[str, dict] = {
    "garamond": {"name": "EB Garamond", "fonts": ["EB Garamond", "Noto Serif Hebrew", *FONTS], "scale": 1.05},
    "libertinus": {"name": "Libertinus Serif", "fonts": [*FONTS[:1], "Noto Serif Hebrew", *FONTS[1:]], "scale": 1.0},
    "noto": {"name": "Noto Serif", "fonts": ["Noto Serif", "Noto Serif Hebrew", *FONTS], "scale": 0.9},
    "gentium": {"name": "Gentium Book Plus", "fonts": ["Gentium Book Plus", "Noto Serif Hebrew", *FONTS], "scale": 1.0},
}
DESIGN_FONT = {"ornamented": "garamond", "plain": "noto"}

# The paper of a flowing setting, in millimetres; a setting that keeps the
# original's pages takes its profile's. The working copies keep a line of
# some seventy characters and give the rest to a wide outer margin, for notes
# by hand.
PAPERS: dict[str, dict] = {
    "octavo": {},
    "a5": {"width": 148, "height": 210, "top": 18, "bottom": 22, "inside": 18, "outside": 16},
    "a4": {"width": 210, "height": 297, "top": 25, "bottom": 30, "inside": 25, "outside": 68,
           "size": 11.0, "note": 9.0, "folio": 9.0},
    "letter": {"width": 215.9, "height": 279.4, "top": 22, "bottom": 28, "inside": 25, "outside": 72,
               "size": 11.0, "note": 9.0, "folio": 9.0},
}
# The share of the original's pages that may run over (and be split a/b) once the
# size is chosen. The size is lowered for the whole volume, a quarter point at
# a time, until no more than this share runs over -- or the profile's floor is
# reached, below which the type would no longer read comfortably.
FIT_SHARE = 0.05
FIT_STEP = 0.25
# The type may not grow past the profile's size: a short page does not ask
# for a larger face, it ends early, as a page ends before a chapter.


@dataclass
class Report:
    pdf: Path
    pages: int = 0                       # physical pages of the PDF
    original_pages: int = 0              # page markers set
    overflow: list[str] = field(default_factory=list)   # labels that ran over
    profile: str = "page_for_page"
    size: float = 0.0                    # the type size chosen for the volume
    tried: list[tuple[float, float]] = field(default_factory=list)  # (size, share)
    flow: bool = False                   # set without the original's pages
    missing_images: list[str] = field(default_factory=list)  # named, not found, left out
    note_style: dict | None = None       # {"original": …, "set": …} (scriptor.notestyle)
    note_form: dict | None = None        # {"original": …, "set": …} (notestyle.resolve_form)
    overrun: str = ""                    # the parallel text's form: extended or extra (OVERRUNS)
    lettered: int = 0                    # enrichments set as lettered notes
    design: str = ""                     # ornamented or plain (DESIGNS)
    font: str = ""                       # the typeface's name
    paper: str = ""                      # a flowing setting's paper (PAPERS)

    @property
    def overflow_share(self) -> float:
        return len(self.overflow) / self.original_pages if self.original_pages else 0.0

    def text(self) -> str:
        per = PROFILES[self.profile]["per_page"]
        from scriptor.notestyle import report, report_form

        missing = ([f"Images not found, left out: {', '.join(self.missing_images)}"]
                   if self.missing_images else []) + report(self.note_style) + report_form(
            self.note_form) + (
            [f"Enrichments as lettered notes: {self.lettered}"] if self.lettered else []) + (
            [f"Design: {self.design}, {self.font}"] if self.design else [])
        if self.flow:
            return "\n".join([f"Written: {self.pdf}",
                              f"Profile: {self.profile}, flowing on {self.paper or 'octavo'}, type {self.size:g} pt",
                              f"PDF pages: {self.pages}"] + missing)
        lines = [
            f"Written: {self.pdf}",
            f"Profile: {self.profile} ({per} page{'s' if per > 1 else ''} per page of the original"
            + (f", {self.overrun} page" if self.overrun else "") + f"), type {self.size:g} pt"
            + (" (tried " + ", ".join(f"{s:g} pt: {r:.0%}" for s, r in self.tried) + ")"
               if len(self.tried) > 1 else ""),
            f"Pages of the original: {self.original_pages}, PDF pages: {self.pages}",
            f"Ran over: {len(self.overflow)} ({self.overflow_share:.1%})"
            + (f" -- {', '.join(self.overflow[:20])}{' …' if len(self.overflow) > 20 else ''}"
               if self.overflow else ""),
        ]
        return "\n".join(lines + missing)


def _labels(marks: list[dict], total: int, per_page: int) -> tuple[list[str], list[str]]:
    """The label of every physical page, and the original's pages that ran over."""
    labels = [""] * total
    overflow = []
    starts = [m["page"] for m in marks] + [total + 1]
    for i, m in enumerate(marks):
        span = starts[i + 1] - starts[i]
        if span > per_page:
            overflow.append(m["label"])
        for k in range(span):
            p = starts[i] + k
            if 1 <= p <= total:
                labels[p - 1] = (m["label"] if span == 1 and per_page == 1
                                 else m["label"] + "abcdefghijklmnopqrstuvwxyz"[min(k, 25)])
    return labels, overflow


def _overflow(pdf: bytes, marks: list[dict], total: int, prof: dict,
              least: float | None) -> tuple[list[str], list[str]]:
    """The label of every physical page, and the original's pages that ran
    over: onto a further page (``_labels``), or where a page runs on
    downwards as long as it needs, longer than ``least`` points. A setting
    tried again is held to the same measure as the one it would replace."""
    labels, over = _labels(marks, total, prof["per_page"])
    if least is not None:
        heights = _heights(pdf)
        over = [m["label"] for m in marks if heights[m["page"] - 1] > least + 0.5]
    return labels, over


def _heights(pdf: bytes) -> list[float]:
    """The height in points of every page of a setting."""
    import pypdf

    return [float(p.mediabox.height) for p in pypdf.PdfReader(io.BytesIO(pdf)).pages]


def _padded(model: dict, prof: dict, marks: list[dict], heights: list[float],
            least: float) -> tuple[dict, dict]:
    """The model and profile again, every page of the original that ended
    above ``least`` points given the room down to it: the room goes on the
    page block that follows (the last page's on the profile), so that the
    setting is the same, only no page is shorter than ``least``."""
    room = [max(0.0, least - heights[m["page"] - 1]) for m in marks]
    blocks, k = [], -1
    for b in model["blocks"]:
        if b["t"] == "page":
            k += 1
            if 0 < k < len(room) and room[k - 1] > 0:
                b = dict(b, pad=round(room[k - 1], 2))
        blocks.append(b)
    last = room[-1] if marks[-1]["page"] == len(heights) else 0.0
    return dict(model, blocks=blocks), dict(prof, last_pad=round(last, 2))


# A page of a parallel text whose translation does not fit the original's
# type area first closes up its paragraphs (no more level with the
# original's), then widens in so many steps out to the profile's margin, then
# begins its text higher, by a third of the way to the top each time; only
# then does it run on.
WIDEN_STEPS = 3
LOOSE_STEPS = 3
_LEVELS = 1 + WIDEN_STEPS + LOOSE_STEPS
# Starting blocks: those a reader sees begin, and so can begin level with
# the original's.
_STARTS = ("para", "quote", "heading", "item", "attribution", "table")


def _block_chars(b: dict) -> int:
    return sum(len(r.get("s", "")) for r in b.get("runs", [])) or 1


def _match(est: list[float], cands: list[float], skip: float = 0.08,
           kinds: tuple[list[str], list[str]] | None = None) -> list[float | None]:
    """Each estimated height its candidate, in order: the paragraphs of the
    translation matched to the beginnings found on the original's page, so
    that the sum of the distances is least. A paragraph may go without one
    (at the cost ``skip``), a beginning without its paragraph. With
    ``kinds`` (of the paragraphs, of the beginnings) verse goes to verse and
    prose to prose."""
    n, m = len(est), len(cands)

    def far(i: int, j: int) -> float:
        d = abs(est[i] - cands[j])
        return d if kinds is None or kinds[0][i] == kinds[1][j] else d + 2 * skip

    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    for j in range(m + 1):
        cost[0][j] = 0.0
    for i in range(1, n + 1):
        for j in range(m + 1):
            best, how = cost[i - 1][j] + skip, "skip"
            if j and cost[i][j - 1] < best:
                best, how = cost[i][j - 1], "unused"
            if j and cost[i - 1][j - 1] + far(i - 1, j - 1) < best:
                best, how = cost[i - 1][j - 1] + far(i - 1, j - 1), "match"
            cost[i][j], back[i][j] = best, how
    out: list[float | None] = [None] * n
    i, j = n, m
    while i > 0:
        how = back[i][j]
        if how == "match":
            out[i - 1] = cands[j - 1]
            i, j = i - 1, j - 1
        elif how == "unused":
            j -= 1
        else:
            i -= 1
    return out


def _frames(model: dict, pairs: list[list], original: Path) -> dict[str, dict]:
    """For every page of the original, as its label: its type area and where
    its paragraphs begin (``frame.read``), and the translation's paragraphs on
    it matched to those beginnings, as block indices with their heights."""
    from scriptor.typeset import frame

    where = {str(label): int(pos) for label, pos in pairs}
    pages: dict[str, dict] = {}
    label, blocks = None, []
    groups: list[tuple[str | None, list[int]]] = []
    for i, b in enumerate(model["blocks"]):
        if b["t"] == "page":
            groups.append((label, blocks))
            label, blocks = b["label"], []
        elif b["t"] in _STARTS and not b.get("cont") and not (b["t"] == "quote" and b.get("gap") == ""):
            # A quotation's lines after its first are one block with it.
            blocks.append(i)
    groups.append((label, blocks))
    for label, idx in groups:
        if label is None or label in pages or label not in where:
            continue
        f = frame.read(original, where[label])
        if f is None:
            continue
        chars = [_block_chars(model["blocks"][i]) for i in idx]
        total = sum(chars) or 1
        span = (f.starts[-1] - f.top) * (1 + 1 / max(1, len(f.starts))) if f.starts else 0.0
        est, run = [], 0
        for c in chars:
            est.append(f.top + span * run / total)
            run += c
        kinds = ["display" if model["blocks"][i]["t"] == "quote" else "para" for i in idx]
        heights = _match(est, f.starts, kinds=(kinds, f.kinds or ["para"] * len(f.starts)))
        pages[label] = {"frame": f, "starts": {i: y for i, y in zip(idx, heights) if y is not None}}
    return pages


def _aligned(model: dict, prof: dict, pages: dict[str, dict], width: float, height: float,
             widen: dict[str, int], lift: dict[str, float] | None = None) -> dict:
    """The model with every page of the original given its type area, in
    millimetres from the edges of a page ``width`` by ``height``, and every
    paragraph found on it the height it begins at.

    The type area keeps the original's measure but stands at the inner edge,
    by the original: the eye's way across is short, and the outer margin
    takes notes. A page in ``widen`` is so many steps along: closed up, then
    nearer the outer margin (``WIDEN_STEPS``), then its text higher up the
    page (``LOOSE_STEPS``). ``lift`` raises a
    page's foot by so many millimetres, so that its notes begin level with
    the original's."""
    lift = lift or {}
    blocks = []
    shift: dict[str, float] = {}
    for label, p in pages.items():
        if widen.get(label, 0) > 0:
            k = min(max(widen[label] - 1 - WIDEN_STEPS, 0), LOOSE_STEPS)
            shift[label] = (max(prof["top"], p["frame"].top * height) - prof["top"]) * k / LOOSE_STEPS
    for i, b in enumerate(model["blocks"]):
        if b["t"] == "page" and b["label"] in pages:
            f = pages[b["label"]]["frame"]
            measure = (f.right - f.left) * width
            left = max(prof["inside"], min(f.left, 1 - f.right) * width)
            right = max(prof["outside"], width - left - measure)
            k = min(max(widen.get(b["label"], 0) - 1, 0), WIDEN_STEPS) / WIDEN_STEPS
            top = max(prof["top"], f.top * height) - shift.get(b["label"], 0.0)
            b = dict(b, frame={"l": round(left, 2),
                               "r": round(right - (right - prof["outside"]) * k, 2),
                               "t": round(top, 2),
                               "b": round(prof["bottom"] + lift.get(b["label"], 0.0), 2)})
        else:
            for label, p in pages.items():
                if i in p["starts"] and label not in shift:
                    b = dict(b, y=round(p["starts"][i] * height, 2))
                    break
        blocks.append(b)
    return dict(model, blocks=blocks)


# Where the original goes on with a long note at the foot of the next page,
# the parallel text does so too, before any other step (``WIDEN_STEPS``):
# the page keeps its height and its measure. Only there: a note is never
# moved on for want of room where the original keeps it on its page. The
# head of the note keeps at least so many words; a page whose note cannot
# give enough, or whose next page would run over by it, takes the other steps.
NOTE_KEEP = 12
NOTE_TRIES = 4
_HOLDS_RUNS = ("para", "quote", "item", "heading", "attribution")


def _cut_words(runs: list[dict], keep: int) -> tuple[list[dict], list[dict]]:
    """The runs of a note cut after its first ``keep`` words."""
    head: list[dict] = []
    for k, r in enumerate(runs):
        if r["t"] != "text":
            head.append(r)
            continue
        parts = re.split(r"(\s+)", r["s"])
        words = sum(1 for p in parts if p and not p.isspace())
        if words < keep:
            head.append(r)
            keep -= words
            continue
        at, seen = 0, 0
        for p in parts:
            at += len(p)
            if p and not p.isspace():
                seen += 1
                if seen == keep:
                    break
        head.append(dict(r, s=r["s"][:at]))
        rest = r["s"][at:].lstrip()
        tail = ([dict(r, s=rest)] if rest else []) + runs[k + 1:]
        return head, tail
    return head, []


def _note_words(runs: list[dict]) -> int:
    return sum(len(r["s"].split()) for r in runs if r["t"] == "text")


def _last_notes(model: dict) -> dict[str, tuple[int, int | None]]:
    """For every page of the original, as its label: the last footnote
    anchored on it, and the block on the next page that can take the rest of
    that note (None where there is none)."""
    out: dict[str, tuple[int, int | None]] = {}
    label, last = None, None
    waiting: str | None = None
    for i, b in enumerate(model["blocks"]):
        if b["t"] == "page":
            if label is not None and last is not None and label not in out:
                out[label] = (last, None)
                waiting = label
            else:
                waiting = None
            label, last = b["label"], None
            continue
        if waiting is not None and b["t"] in _HOLDS_RUNS and b.get("runs"):
            out[waiting] = (out[waiting][0], i)
            waiting = None
        for r in b.get("runs", []):
            if r["t"] == "note":
                n = model["notes"].get(str(r["id"]))
                if n is not None and not n.get("end"):
                    last = r["id"]
    return out


def _split_notes(model: dict, splits: dict[str, int]) -> dict:
    """The model with the last note of every page in ``splits`` cut, so many
    of its words gone on to the foot of the next page: a note without a
    number there, at the head of the next page's notes."""
    if not splits:
        return model
    found = _last_notes(model)
    notes = dict(model["notes"])
    blocks = list(model["blocks"])
    for label, moved in splits.items():
        if moved <= 0 or label not in found or found[label][1] is None:
            continue
        nid, at = found[label]
        n = notes[str(nid)]
        head, tail = _cut_words(n["runs"], max(NOTE_KEEP, _note_words(n["runs"]) - moved))
        if not tail:
            continue
        notes[str(nid)] = dict(n, runs=head)
        b = blocks[at]
        blocks[at] = dict(b, runs=[{"t": "notecont", "runs": tail}] + list(b["runs"]))
    return dict(model, notes=notes, blocks=blocks)


# A block of lines higher up a page counts as notes where its lines are
# smaller than this share of the volume's line of text.
NOTE_LINE = 0.9


# The parallel text's type, beside its original: as large as the original's
# looks, so that one scale reads both. A setting's type takes so much of its
# line pitch; a scan's page may be larger than the book's, and its type with it.
PITCH_SHARE = 0.86


def _size_of(pages: dict[str, dict], height: float, least: float) -> float:
    """The size of type, in points, for a parallel text on pages ``height``
    millimetres high: ``PITCH_SHARE`` of the original's line pitch, the middle
    value over its pages, by quarter points; never below ``least``."""
    pitches = sorted(p["frame"].pitch for p in pages.values() if p["frame"].pitch)
    if not pitches:
        return least
    pitch = pitches[len(pitches) // 2] * height * 72 / 25.4
    return max(least, round(PITCH_SHARE * pitch * 4) / 4)


def _notes_at_foot(f, pages: dict[str, dict]) -> bool:
    """Has the original's page notes at its foot: found there, or a block of
    lines higher up smaller than the volume's line of text (``Frame.high``)."""
    if f.notes is not None:
        return True
    if f.high is None or not f.high_line:
        return False
    lines = sorted(p["frame"].line for p in pages.values() if p["frame"].line)
    return bool(lines) and f.high_line < NOTE_LINE * lines[len(lines) // 2]


def _continue_notes(model: dict, pages: dict, prof: dict, s: float, least: float,
                    back: list[str], splits: dict[str, int], attempt, aligned: dict,
                    chosen: tuple) -> tuple:
    """Let the last note of each page in ``back`` go on at the foot of the next
    page, as many words as its page runs over by (``splits``, which
    ``attempt`` sets); undone where the page still runs over or the next one
    comes to. Returns the model set last and its setting."""
    found = _last_notes(model)
    order = [m["label"] for m in chosen[2]]
    nxt = dict(zip(order, order[1:]))
    note = prof["note"] * s / prof["size"]
    trying = set()
    for _ in range(NOTE_TRIES):
        heights = _heights(chosen[1])
        first = {m["label"]: m["page"] for m in chosen[2]}
        grow = []
        for lb in back:
            if lb not in chosen[5] or lb not in found or found[lb][1] is None or lb not in first:
                continue
            words = _note_words(model["notes"][str(found[lb][0])]["runs"])
            f = pages[lb]["frame"]
            # So many lines of notes too many, and a line more; so many
            # words to a line of the measure, at about half an em a
            # character and six characters a word.
            lines = (heights[first[lb] - 1] - least) / (note * 1.3) + 1
            per_line = (f.right - f.left) * prof["width"] * 72 / 25.4 / (note * 0.45) / 6.2
            want = splits.get(lb, 0) + max(3, round(lines * per_line))
            if want > words - NOTE_KEEP:
                # More than the note can give: the page runs on.
                splits.pop(lb, None)
                continue
            splits[lb] = want
            grow.append(lb)
        trying |= set(grow)
        if not grow:
            break
        before = set(chosen[5])
        aligned, chosen = attempt()
        worse = [lb for lb in trying if nxt.get(lb) in chosen[5] and nxt.get(lb) not in before]
        for lb in worse:
            splits.pop(lb, None)
            found.pop(lb, None)
        trying -= set(worse)
        if worse:
            aligned, chosen = attempt()
    undone = [lb for lb in splits if lb in chosen[5]]
    for lb in undone:
        splits.pop(lb)
    if undone:
        aligned, chosen = attempt()
    return aligned, chosen


def _page_ends(model: dict) -> None:
    """Mark the part of a paragraph that ends a page, its sentence going on
    on the next: a setter fills its last line out to the right edge rather
    than leave it short (``ends``)."""
    blocks = model["blocks"]
    for i in range(len(blocks) - 2):
        a, p, c = blocks[i], blocks[i + 1], blocks[i + 2]
        if a["t"] == "para" and p["t"] == "page" and c["t"] == "para" and c.get("cont"):
            a["ends"] = i


def _carry_over(model: dict, ids: dict[int, tuple[float, int]]) -> dict | None:
    """The model with the words of the last line of each page-ending part in
    ``ids`` (with how full that line is and how many lines the part has)
    moved to the part that goes on over the leaf; None if none could be."""
    blocks = list(model["blocks"])
    done = False
    for i, b in enumerate(blocks):
        if b.get("ends") not in ids or "ends" not in b or i + 2 >= len(blocks):
            continue
        runs = list(b["runs"])
        k = len(runs) - 1
        while k >= 0 and runs[k].get("t") == "text" and not runs[k]["s"].strip():
            k -= 1
        if k < 0 or runs[k].get("t") != "text":
            continue
        text = runs[k]["s"].rstrip()
        fill, lines = ids[b["ends"]]
        total = sum(len(r.get("s", "")) for r in runs)
        # So many characters stand on the last line, about.
        want = fill * total / max(1.0, lines - 1 + fill)
        cut = text.rfind(" ")
        while cut > 0 and len(text) - cut - 1 < want - 1:
            nxt_cut = text.rfind(" ", 0, cut)
            if nxt_cut <= 0 or len(text) - nxt_cut - 1 > want + 3:
                break
            cut = nxt_cut
        if cut <= 0:
            continue
        runs[k] = dict(runs[k], s=text[:cut])
        nxt = blocks[i + 2]
        blocks[i] = dict(b, runs=runs[:k + 1], fill=False)
        blocks[i + 2] = dict(nxt, runs=[{"t": "text", "s": text[cut + 1:] + " "}] + list(nxt["runs"]))
        done = True
    return dict(model, blocks=blocks) if done else None


def _feet(pdf: bytes, note: float) -> dict[int, tuple[float, float]]:
    """For each page (from 1) with notes: where its notes begin and where
    its text above them ends, in points from the top. A line of notes is one
    set no larger than ``note`` points; the folio below them is passed over."""
    import pymupdf

    out = {}
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        for n, page in enumerate(doc, 1):
            lines = []
            for blk in page.get_text("dict")["blocks"]:
                for ln in blk.get("lines", []):
                    sizes = [sp["size"] for sp in ln["spans"] if sp["text"].strip()]
                    if sizes:
                        lines.append((ln["bbox"][1], ln["bbox"][3], max(sizes)))
            lines.sort()
            body = [ln for ln in lines if ln[2] > note + 0.3]
            if not body:
                continue
            # The folio: the last line, alone at the foot.
            last = body[-1]
            if last[0] > page.rect.height * 0.9 and len(body) > 1:
                body = body[:-1]
            end = body[-1][1]
            notes = [ln for ln in lines if ln[2] <= note + 0.3 and ln[0] > end]
            if notes:
                out[n] = (notes[0][0], end)
    return out


def _compile(model: dict, prof: dict, size: float,
             ends: list | None = None) -> tuple[bytes, list[dict], int]:
    """One setting of the volume at ``size``: the PDF, the page markers with
    the physical page each landed on, and the number of pages. ``ends``, if
    given, receives how full the last line of each part of a paragraph that
    ends a page is."""
    import pypdf
    import typst

    scale = size / prof["size"]
    model = dict(model, profile=dict(prof, size=size, note=round(prof["note"] * scale, 2)))
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        shutil.copyfile(TEMPLATE, tmp / "main.typ")
        # Typst reads files only below its root: the images go there, under
        # names of their own.
        def placed(b: dict, name: str) -> dict:
            if b["t"] in ("image", "titleimage") and b.get("path"):
                (tmp / "img").mkdir(exist_ok=True)
                name = f"img/{name}{Path(b['path']).suffix.lower()}"
                shutil.copyfile(b["path"], tmp / name)
                return dict(b, file=name)
            return b

        blocks = [placed(b, str(k)) for k, b in enumerate(model["blocks"])]
        # The images on the source's own pages of front matter (a map, a
        # frontispiece) go there too.
        front_pages = [dict(p, blocks=[placed(b, f"fm{i}-{k}") for k, b in enumerate(p["blocks"])])
                       for i, p in enumerate(model.get("front_pages") or [])]
        model = dict(model, blocks=blocks, front_pages=front_pages)
        (tmp / "doc.json").write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        compiler = typst.Compiler(str(tmp / "main.typ"), root=str(tmp), font_paths=[str(FONT_DIR)])
        pdf = compiler.compile()
        marks = json.loads(compiler.query("<pmark>", field="value"))
        if ends is not None:
            # Where each such part ends, and how many lines it has there.
            starts = {(m["id"]): m for m in json.loads(compiler.query("<pstart>", field="value"))}
            for e in json.loads(compiler.query("<pend>", field="value")):
                a = starts.get(e["id"])
                pitch = size * 1.25 * (1 + prof["leading"])
                e["lines"] = 1 + round((e["y"] - a["y"]) / pitch) if a and a["page"] == e["page"] else 1
                ends.append(e)
        if model["meta"].get("flow"):
            # Where the text begins: the pages before it are front matter.
            starts = json.loads(compiler.query("<bodystart>", field="value"))
            marks = [{"label": "", "page": starts[0]["page"]}] if starts else []
    return pdf, marks, len(pypdf.PdfReader(io.BytesIO(pdf)).pages)


_ROMAN = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
          (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]


def _roman_value(label: str) -> int | None:
    """The value of a Roman label ("vii", "VII" -> 7), None for others."""
    if not label or not re.fullmatch(r"[ivxlcdm]+|[IVXLCDM]+", label):
        return None
    value, rest = 0, label.lower()
    for n, sym in _ROMAN:
        while rest.startswith(sym):
            value += n
            rest = rest[len(sym):]
    return value if not rest else None


def _front_start(front: int, first_label: str) -> int:
    """The Roman number of the first page of the front matter.

    Where the source's own front matter begins with a Roman page (a preface
    on vii), the front matter set before it counts up to that page, as the
    source's did; otherwise it counts from i.
    """
    v = _roman_value(first_label)
    return v - front if v is not None and v > front else 1


def _to_roman(n: int) -> str:
    out = ""
    for value, sym in _ROMAN:
        while n >= value:
            out += sym
            n -= value
    return out


def _beside(front: list[str], marks: list[dict], total: int) -> list[tuple[str, int]]:
    """For every page of a parallel-text setting, the page of the original it
    stands beside: its label and which occurrence of that label it is (the
    second "1" is the second "1"). A page of the front matter stands beside
    the original's page of its own label; a page of the text beside the page
    whose marker it follows, and so does an extra page."""
    keys: list[tuple[str, int]] = []
    seen: dict[str, int] = {}
    for label in front:
        seen[label] = seen.get(label, 0) + 1
        keys.append((label, seen[label]))
    seen = {}
    starts = [m["page"] for m in marks] + [total + 1]
    for i, m in enumerate(marks):
        seen[m["label"]] = seen.get(m["label"], 0) + 1
        keys += [(m["label"], seen[m["label"]])] * (starts[i + 1] - starts[i])
    return keys[:total]


def _with_original(writer, keys: list[tuple[str, int]], pairs: list[list],
                   original: Path) -> None:
    """Put the original's page in front of every page of a parallel-text setting,
    so that a viewer showing two pages at a time shows them side by side;
    ``keys`` says which page that is (``_beside``).

    Which page of the original carries which label: the pagination sidecar's
    ``[label, pos]`` where there is one, else the original's page labels. A
    page without a partner -- the title, the contents -- gets a blank page
    on its left, unless an unpaired page of the original in front of the
    text is left for it.
    """
    import pypdf
    from pypdf.generic import NameObject

    reader = pypdf.PdfReader(str(original))
    if pairs:
        listed = [(str(label), int(pos) - 1) for label, pos in pairs]
    else:
        listed = [(label, i) for i, label in enumerate(reader.page_labels)]
    where: dict[tuple[str, int], int] = {}
    seen: dict[str, int] = {}
    for label, idx in listed:
        seen[label] = seen.get(label, 0) + 1
        where[(label, seen[label])] = idx
    idxs = [where.get(k) for k in keys]
    used = {x for x in idxs if x is not None}
    if used:
        # The original's pages in front of the first one paired -- the cover
        # sheet of a journal article, an unnumbered title -- stand beside the
        # setting's unpaired pages in front of it, from the back: the cover
        # sheet beside its imprint, so that the original is there whole.
        lead = next(i for i, x in enumerate(idxs) if x is not None)
        spare = [j for j in range(min(used)) if j not in used]
        empty = [i for i in range(lead) if idxs[i] is None]
        for i, j in zip(reversed(empty), reversed(spare)):
            idxs[i] = j
    # From the back, so that every index in front stays where it was.
    for i in reversed(range(len(keys))):
        idx = idxs[i]
        if idx is not None and 0 <= idx < len(reader.pages):
            writer.insert_page(reader.pages[idx], i)
            page = writer.pages[i]
            if "/Annots" in page:
                # The original's own links point into a file that is not here.
                del page[NameObject("/Annots")]
        else:
            box = writer.pages[i].mediabox
            writer.insert_blank_page(width=box.width, height=box.height, index=i)


# The widths in millimetres an extra page may take from its original: a scan
# whose pages declare a size far from any book's is scaled into them.
EXTRA_WIDTH = (100.0, 230.0)


def _page_size(original: Path | None, pairs: list[list], width: float,
               ratio: float) -> tuple[float, float]:
    """Width and height in millimetres of the extra page: those of the
    original's page where its PDF is given, the middle value over its pages
    of text, so that a plate or a folded map does not decide it; else
    ``width`` and ``ratio`` times as high."""
    sizes = []
    if original is not None:
        import pypdf

        pages = pypdf.PdfReader(str(original)).pages
        chosen = ([int(pos) - 1 for _, pos in pairs if 0 < int(pos) <= len(pages)]
                  or range(len(pages)))
        sizes = sorted((float(pages[i].mediabox.height) / float(pages[i].mediabox.width),
                        float(pages[i].mediabox.width) * 25.4 / 72)
                       for i in chosen if float(pages[i].mediabox.width) > 0)
    if not sizes:
        return width, round(width * ratio, 1)
    ratio, width = sizes[len(sizes) // 2]
    ratio = min(max(ratio, 1.0), 2.0)
    width = min(max(width, EXTRA_WIDTH[0]), EXTRA_WIDTH[1])
    return round(width, 1), round(width * ratio, 1)


def _page_pairs(master: Path, sidecar: str | Path | None) -> list[list]:
    """``[label, pos]`` for every page the pagination sidecar knows, in its
    order: which physical page of the original's PDF carries which label."""
    path = Path(sidecar) if sidecar else master.with_name(master.name + ".pagination.json")
    if not path.exists():
        return []
    pages = json.loads(path.read_text(encoding="utf-8")).get("pages", [])
    return [[p["label"], p["pos"]] for p in pages
            if p.get("label") is not None and p.get("pos") is not None]


def typeset(master: str | Path, out: str | Path, profile: str = "page_for_page", *,
            size: float | None = None, title_page: bool = True,
            lang: str | None = None, flow: bool = False, marks: str = "inline",
            pagination: str | Path | None = None,
            original: str | Path | None = None, note_style: str = "auto",
            enrichments: str = "notes", running_heads: bool = True,
            note_form: str = "auto", overrun: str = "extended",
            design: str | None = None, font: str | None = None, paper: str = "octavo",
            colophon_note: str = "") -> Report:
    """Set ``master`` as a PDF at ``out``.

    Without ``size`` the type size is fitted to the volume (``FIT_SHARE``);
    with it, that size is used as given. With ``flow`` the text runs on
    without the source's pages and is set at the profile's size; ``marks``
    says where the source's page numbers stand then: ``inline`` in brackets
    in the text, ``margin`` in the outer margin beside the line, with a
    stroke in the text where the page begins.

    ``pagination`` is the pagination sidecar (spec §6.3) that says which
    page of the original's PDF carries which label; by default the master's own.
    A translation has none of its own and is given its original's.

    ``note_style`` says on which side of the punctuation the note numbers
    stand (``scriptor.notestyle``): by default the original's, unless the
    language the volume is set in forbids it. ``enrichments`` says where the
    enrichments go, as lettered notes, in the text or nowhere
    (``typeset.enrichments``). ``note_form`` prints the
    numbers raised or raised with a bracket, by default as the original does.
    ``running_heads`` sets the
    volume's title and the chapter at the head of the page, where the profile
    has room for them. ``overrun`` is the parallel text's form where a page needs
    more room than the original's (``OVERRUNS``).

    ``design`` is ``ornamented`` or ``plain`` (``DESIGNS``), by default the
    one that fits the text: plain for an essay, ornamented for a book.
    ``font`` is one of ``FONT_SETS``, by default the design's. ``paper`` is
    the page of a flowing setting (``PAPERS``).

    ``colophon_note`` is added to the colophon behind the citation of the
    original (``model.note_paragraphs``).
    """
    import pypdf

    profile = ALIASES.get(profile, profile)
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r} (known: {', '.join(PROFILES)})")
    if original is not None and (flow or not PROFILES[profile].get("auto_height")):
        raise ValueError("an original goes along only with the parallel profile")
    if marks not in ("inline", "margin"):
        raise ValueError(f"unknown marks {marks!r} (known: inline, margin)")
    if overrun not in OVERRUNS:
        raise ValueError(f"unknown overrun {overrun!r} (known: {', '.join(OVERRUNS)})")
    if overrun != "extended" and (profile != "parallel" or flow):
        raise ValueError("an extra page goes along only with the parallel profile, not flowing")
    if design is not None and design not in DESIGNS:
        raise ValueError(f"unknown design {design!r} (known: {', '.join(DESIGNS)})")
    if font is not None and font not in FONT_SETS:
        raise ValueError(f"unknown font {font!r} (known: {', '.join(FONT_SETS)})")
    if paper not in PAPERS:
        raise ValueError(f"unknown paper {paper!r} (known: {', '.join(PAPERS)})")
    if paper != "octavo" and not flow:
        raise ValueError("a paper is chosen only for a flowing setting; the others keep the original's pages")
    master, out = Path(master), Path(out)
    pairs = _page_pairs(master, pagination)
    model = document_model(master, flow=flow, note_style=note_style, lang=lang, enrichments=enrichments,
                           note_form=note_form, colophon_note=colophon_note)
    design = design or ("plain" if model["meta"].get("essay") else "ornamented")
    font = font or DESIGN_FONT[design]
    face = FONT_SETS[font]
    prof = dict(PROFILES[profile], title_page=title_page, marks=marks)
    if flow:
        prof.update(PAPERS[paper])
    # The sizes of the profile are those of Libertinus; another face is set
    # so that its body looks as large.
    for key in ("size", "min_size", "note"):
        prof[key] = round(prof[key] * face["scale"], 2)
    prof.update(fonts=face["fonts"], design=design)
    model["meta"]["design"], model["meta"]["font"] = design, face["name"]
    prof["running_heads"] = running_heads and prof.get("running_heads", False)
    extra = prof.pop("extra", None)
    # The parallel text's page has the size of the original's, in both forms:
    # in a viewer showing two pages at a time the two then share one scale.
    # Where a page needs more room, the extra form adds a page, the extended
    # form runs the page on downwards; a page that needs less keeps the
    # original's height, its notes at its foot.
    least = None
    if extra is not None:
        width, height = _page_size(Path(original) if original else None, pairs,
                                   prof["width"], extra["ratio"])
        prof.update(width=width, min_size=round(extra["min_size"] * face["scale"], 2))
        if overrun == "extra":
            prof.update(auto_height=False, height=height)
        else:
            least = height * 72 / 25.4
            prof["least"] = round(least, 2)
    if not flow:
        _page_ends(model)
    if lang:
        model["meta"]["lang"] = lang
    model["citation"] = colophon.citation(model["meta"].get("original"), model["meta"].get("lang"))
    model["provenance"] = colophon.pdf(model, overrun if profile == "parallel" else profile, marks)

    tried: list[tuple[float, float]] = []
    chosen = setting = None
    # A parallel text beside its original's PDF, on pages of the original's
    # size, stands in the original's type area, its paragraphs level with
    # the original's (``_frames``); at one size, its pages widening one by
    # one where they do not fit, then letting go of the original's heights.
    pages = (_frames(model, pairs, Path(original))
             if original is not None and extra is not None and not flow else {})
    if pages:
        s = size if size is not None else _size_of(pages, height, prof["min_size"])
        widen: dict[str, int] = {}

        lift: dict[str, float] = {}

        splits: dict[str, int] = {}

        def attempt() -> tuple:
            aligned = _aligned(_split_notes(model, splits), prof, pages, prof["width"], height, widen, lift)
            pdf, pmarks, total = _compile(aligned, prof, s)
            labels, over = _overflow(pdf, pmarks, total, prof, least)
            return aligned, (s, pdf, pmarks, total, labels, over)

        aligned, chosen = attempt()
        if least is not None:
            # Where the original itself goes on with a note on the next page
            # -- notes stand at its foot, and none is anchored there -- the
            # translation does so first, before any other step.
            noted = _last_notes(model)
            order = [m["label"] for m in chosen[2]]
            nxt = dict(zip(order, order[1:]))
            goes_on = [lb for lb in chosen[5] if lb in pages and lb in noted
                       and nxt.get(lb) in pages and nxt[lb] not in noted
                       and _notes_at_foot(pages[nxt[lb]]["frame"], pages)]
            if goes_on:
                aligned, chosen = _continue_notes(model, pages, prof, s, least, goes_on, splits,
                                                  attempt, aligned, chosen)
        most = _LEVELS
        for _ in range(most):
            grow = [lb for lb in chosen[5] if lb in pages and widen.get(lb, 0) < most]
            if not grow:
                break
            for lb in grow:
                widen[lb] = widen.get(lb, 0) + 1
            aligned, chosen = attempt()
        # What does not fit even so goes back to the original's type area, a
        # comfortable line, and runs on.
        back = [lb for lb in chosen[5] if widen.get(lb, 0) >= most]
        if back:
            for lb in back:
                widen[lb] = 0
            aligned, chosen = attempt()
        # The notes of a page that fits begin level with the original's, as
        # far as the room between its text and its notes allows.
        if least is None:
            first = {m["label"]: m["page"] for m in chosen[2]}
            feet = _feet(chosen[1], round(prof["note"] * s / prof["size"], 2))
            for label, p in pages.items():
                at = first.get(label)
                if p["frame"].notes is None or label in chosen[5] or at not in feet:
                    continue
                top, end = feet[at]
                want = p["frame"].notes * height * 72 / 25.4
                # Room the text leaves: what lies between it and its notes
                # beyond the rule and the air a page full to its notes has.
                room = top - end - (3.2 * s + 6)
                up = min(top - want, room)
                if up > 2:
                    lift[label] = round(up * 25.4 / 72, 2)
            if lift:
                aligned, again = attempt()
                worse = [lb for lb in again[5] if lb not in chosen[5]]
                for lb in worse:
                    lift.pop(lb, None)
                if worse:
                    aligned, again = attempt()
                chosen = again
        model = aligned
        tried.append((s, len(chosen[5]) / len(chosen[2]) if chosen[2] else 0.0))
    candidates = [size] if size is not None else []
    if pages:
        candidates = []
    elif size is None and flow:
        candidates.append(prof["size"])
    elif size is None:
        s = prof["size"]
        while s >= prof["min_size"] - 1e-9:
            candidates.append(round(s, 2))
            s -= FIT_STEP
    for s in candidates:
        pdf, pmarks, total = _compile(model, prof, s)
        if flow:
            chosen = (s, pdf, pmarks, total, [], [])
            tried.append((s, 0.0))
            break
        labels, overflow = _overflow(pdf, pmarks, total, prof, least)
        share = len(overflow) / len(pmarks) if pmarks else 0.0
        tried.append((s, share))
        setting = (s, pdf, pmarks, total, labels, overflow)
        if not overflow:
            chosen = setting
            break
        # One page may always run over: that is what a/b is for, and in a
        # short article one page is already more than the share. Where a
        # page run over puts the rest out of recto and verso, a smaller size
        # without one is looked for first, down to the floor.
        if chosen is None and len(overflow) <= max(1, int(FIT_SHARE * len(pmarks))):
            chosen = setting
            if not prof.get("parity"):
                break
    s, pdf, pmarks, total, labels, overflow = chosen or setting
    if not flow and any("ends" in b for b in model["blocks"]):
        # A part of a paragraph that ends a page, its last line nearly full
        # or holding a word or so alone, is filled out to the right edge.
        found: list[dict] = []
        _compile(model, prof, s, found)
        # Nearly full: filled out. A word alone under a long paragraph: the
        # spaces above take it up. Under a short one, it goes over the leaf.
        first = found
        fill = {e["id"] for e in found if e["fill"] > 0.8 or (e["fill"] < 0.15 and e["lines"] >= 6)}
        alone = {e["id"] for e in found if e["fill"] < 0.15 and e["lines"] < 6}
        sizes = {e["id"]: (e["fill"], e["lines"]) for e in found}
        if fill:
            filled = dict(model, blocks=[dict(b, fill=True) if b.get("ends") in fill and "ends" in b
                                         else b for b in model["blocks"]])
            found = []
            again = _compile(filled, prof, s, found)
            if again[2] <= total and _overflow(*again, prof, least)[1] == overflow:
                model, (pdf, pmarks, total) = filled, again
                # A word the spaces could not take up goes over the leaf
                # with the rest of its sentence.
                alone |= {e["id"] for e in found if e["fill"] < 0.15}
                sizes.update({e["id"]: (e["fill"], e["lines"]) for e in found if e["id"] not in sizes or e["fill"] < 0.15})
            else:
                alone |= fill & {e["id"] for e in first if e["fill"] < 0.15}
        moved = _carry_over(model, {i: sizes[i] for i in alone if i in sizes})
        if moved is not None:
            again = _compile(moved, prof, s)
            if again[2] <= total and _overflow(*again, prof, least)[1] == overflow:
                model, (pdf, pmarks, total) = moved, again
    if least is not None and pmarks:
        pdf, pmarks, total = _compile(*_padded(model, prof, pmarks, _heights(pdf), least), s)
    if pmarks:
        # The labels of the setting written, not of one tried before it.
        labels = _labels(pmarks, total, prof["per_page"])[0]

    reader = pypdf.PdfReader(io.BytesIO(pdf))
    writer = pypdf.PdfWriter(clone_from=reader)
    if pairs:
        writer.add_metadata({"/ScriptorOriginalPages": json.dumps(pairs, ensure_ascii=False)})
    body = pmarks[0]["page"] - 1 if pmarks else total
    if body:
        # The front matter counts in the source's own figures: "I" before "II".
        first = pmarks[0]["label"] if pmarks else ""
        writer.set_page_label(0, body - 1,
                              style="/R" if _roman_value(first) and first.isupper() else "/r",
                              start=_front_start(body, first))
    if original is not None:
        # The synopsis in one file: the original's page on the left of every
        # spread, the translation's page on the right, each with its label
        # (beside an extra page: 50 on the left, 50b on the right).
        start = _front_start(body, pmarks[0]["label"] if pmarks else "")
        front = [_to_roman(start + i) for i in range(body)]
        keys = _beside(front, pmarks, total)
        _with_original(writer, keys, pairs, Path(original))
        for i, ((left, _), right) in enumerate(zip(keys, front + labels[body:])):
            writer.set_page_label(2 * i, 2 * i, prefix=left)
            writer.set_page_label(2 * i + 1, 2 * i + 1, prefix=right)
        writer.page_layout = "/TwoPageLeft"
    elif flow and body < total:
        writer.set_page_label(body, total - 1, style="/D", start=1)
    else:
        for i, label in enumerate(labels):
            if label:
                writer.set_page_label(i, i, prefix=label)
    if prof["per_page"] == 2 and not flow:
        writer.page_layout = "/TwoPageLeft"
    # The window shows the title, not the file name; and the file keeps the
    # version Typst wrote (pypdf would declare 1.3, older than tagged PDF).
    writer.create_viewer_preferences()
    writer.viewer_preferences.display_doctitle = True
    writer.pdf_header = reader.pdf_header
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    return Report(pdf=out, pages=total, original_pages=0 if flow else len(pmarks),
                  overflow=overflow, profile=profile, size=s, tried=tried,
                  flow=flow, missing_images=model["missing_images"],
                  note_style=model["meta"].get("note_style"),
                  note_form=model["meta"].get("note_form"),
                  lettered=model["meta"].get("lettered", 0),
                  overrun=overrun if profile == "parallel" else "",
                  design=design, font=face["name"], paper=paper if flow else "")


def main(src: Path, out: Path | None, profile: str, size: float | None,
         title_page: bool, lang: str | None, flow: bool = False, marks: str = "inline",
         check: bool = False, pagination: Path | None = None,
         original: Path | None = None, note_style: str = "auto", enrichments: str = "notes",
         running_heads: bool = True, note_form: str = "auto",
         overrun: str = "extended", design: str | None = None, font: str | None = None,
         paper: str = "octavo", colophon_note: str = "") -> int:
    try:
        import pypdf  # noqa: F401
        import typst  # noqa: F401
    except ImportError:
        print("scriptor typeset needs the optional dependencies: "
              "pip install 'archilles-scriptor[pdf]' (typst, pypdf)")
        return 2
    out = out or Path.cwd() / (f"{src.stem}.{profile}{'.flow' if flow else ''}"
                               f"{'.extra' if overrun == 'extra' else ''}"
                               f"{'.mit-original' if original else ''}.pdf")
    report = typeset(src, out, profile, size=size, title_page=title_page, lang=lang, flow=flow,
                     marks=marks, pagination=pagination, original=original,
                     note_style=note_style, enrichments=enrichments, running_heads=running_heads,
                     note_form=note_form, overrun=overrun, design=design, font=font, paper=paper,
                     colophon_note=colophon_note)
    print(report.text())
    if check:
        from scriptor.typeset.acceptance import accept

        acceptance = accept(out)
        print(acceptance.text())
        if acceptance.checked and not acceptance.ok:
            return 1
    return 0
