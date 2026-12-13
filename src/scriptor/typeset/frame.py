"""The type area of an original's page and where its paragraphs begin, read
from the page's image.

A parallel text sets each page of the translation beside its page of the
original. It reads best where the translation stands where the original
stands: in the same type area, each paragraph beginning no higher than its
counterpart. A scan has no text to ask, so the image is read instead:

* the page is rendered small and in grey, and its rows of ink are its lines;
* a line far thinner than the others is a rule, and the line above the first
  one that is set apart is a running head;
* the lines below the last wide gap, smaller than the body's, are notes;
* above the text may stand a masthead or a title: lines larger, centred or
  set apart, which the text begins below;
* the body's left and right edges are where most of its lines begin and end;
* a line standing in from the left that also ends short of the right is
  verse or a quotation set off ("display"); a run of such lines is one block;
* a body line begins a paragraph where it is indented, where a gap stands
  above it, where the line above it ends short, or where a display block
  ends above it; a display block begins where its first line stands, or
  where a gap parts it (a stanza).

All lengths are fractions of the page's width or height, so that they hold
for the page as the setting draws it, whatever its size.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

DPI = 100


@dataclass
class Frame:
    left: float                  # the body's left edge, a fraction of the width
    right: float                 # its right edge
    top: float                   # the top of its first line, a fraction of the height
    starts: list[float] = field(default_factory=list)   # where paragraphs begin (tops)
    kinds: list[str] = field(default_factory=list)      # "para" or "display", for each start
    notes: float | None = None   # the top of the notes at its foot, where it has notes
    line: float = 0.0            # the height of a line of its text, a fraction of the height
    pitch: float = 0.0           # from one line of its text to the next, a fraction of the height
    # A block of smaller lines below a wide gap higher up the page than notes
    # are looked for: the rest of a long note from the page before, as a rule
    # -- its top and the height of its lines, fractions of the height. Not
    # taken for notes here: a head above the text looks the same on its page;
    # the volume's line tells the two apart (``typeset``).
    high: float | None = None
    high_line: float | None = None

    def public(self) -> dict:
        return {"left": round(self.left, 4), "right": round(self.right, 4),
                "top": round(self.top, 4), "starts": [round(s, 4) for s in self.starts],
                "kinds": list(self.kinds), "notes": self.notes}


def _lines(gray: list[list[int]], w: int, h: int) -> list[dict]:
    """The rows of ink, each with its top, bottom, first and last column."""
    dark = 128
    # Scanner edges and the shadow of the binding: columns dark nearly all the
    # way down are no text.
    col_ink = [sum(1 for y in range(h) if gray[y][x] < dark) for x in range(w)]
    live = [c < 0.45 * h for c in col_ink]
    row_ink = [sum(1 for x in range(w) if live[x] and gray[y][x] < dark) for y in range(h)]
    # A row of text has ink across the line; between lines a grey ground or
    # a speck leaves far less. The bar is set by the page's own ink.
    inked = sorted(r for r in row_ink if r > 0)
    floor = max(2, int(0.004 * w), int(0.06 * inked[int(0.9 * (len(inked) - 1))]) if inked else 0)
    lines, y = [], 0
    while y < h:
        if row_ink[y] >= floor:
            top = y
            while y < h and row_ink[y] >= floor:
                y += 1
            xs = [x for x in range(w) if live[x] and any(gray[r][x] < dark for r in range(top, y))]
            if xs:
                lines.append({"top": top, "bottom": y, "x0": xs[0], "x1": xs[-1], "ink": sum(row_ink[top:y])})
        y += 1
    # Accents, ascenders and descenders set apart by a row or two belong to
    # their line, as long as the two together are no taller than a line.
    sizes = sorted(ln["bottom"] - ln["top"] for ln in lines if ln["bottom"] - ln["top"] > 3)
    full = sizes[int(0.75 * (len(sizes) - 1))] if sizes else 0
    merged: list[dict] = []
    for ln in lines:
        if merged and ln["top"] - merged[-1]["bottom"] <= max(2, 0.3 * full) \
                and ln["bottom"] - merged[-1]["top"] <= 1.3 * full:
            m = merged[-1]
            m.update(bottom=ln["bottom"], x0=min(m["x0"], ln["x0"]), x1=max(m["x1"], ln["x1"]),
                     ink=m["ink"] + ln["ink"])
        else:
            merged.append(dict(ln))
    # Lines set close touch: a band two or three lines high is parted at its
    # thinnest row, until no band is taller than a line.
    out: list[dict] = []
    todo = merged[::-1]
    while todo:
        ln = todo.pop()
        tall = ln["bottom"] - ln["top"]
        if full and tall > 1.45 * full:
            lo, hi = ln["top"] + int(0.5 * full), ln["bottom"] - int(0.5 * full)
            if hi > lo:
                cut = min(range(lo, hi), key=lambda r: row_ink[r])
                # A valley between two lines, not the middle of large letters.
                if row_ink[cut] > 0.35 * _median(row_ink[ln["top"]:ln["bottom"]]):
                    out.append(ln)
                    continue
                for a, b in ((cut + 1, ln["bottom"]), (ln["top"], cut)):
                    xs = [x for x in range(w) if live[x] and any(gray[r][x] < dark for r in range(a, b))]
                    if xs and b > a:
                        todo.append({"top": a, "bottom": b, "x0": xs[0], "x1": xs[-1], "ink": sum(row_ink[a:b])})
                continue
        out.append(ln)
    return out


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    return s[len(s) // 2] if s else 0.0


def read(pdf: str | Path, pos: int) -> Frame | None:
    """The frame of page ``pos`` (from 1) of ``pdf``; None where it holds too
    few lines to tell (a plate, a blank page)."""
    import pymupdf

    with pymupdf.open(pdf) as doc:
        if not 0 < pos <= len(doc):
            return None
        pix = doc[pos - 1].get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY, alpha=False)
    w, h, data = pix.width, pix.height, pix.samples
    gray = [data[y * pix.stride:y * pix.stride + w] for y in range(h)]
    lines = _lines(gray, w, h)
    tall = [ln["bottom"] - ln["top"] for ln in lines if ln["bottom"] - ln["top"] > 2]
    if len(tall) < 4:
        return None
    height = _median(tall)
    # Rules are lines of a pixel or two; they part, they say nothing.
    lines = [ln for ln in lines if ln["bottom"] - ln["top"] > 0.4 * height]
    if len(lines) < 4:
        return None
    gaps = [b["top"] - a["bottom"] for a, b in zip(lines, lines[1:])]
    gap = _median(gaps)
    # A running head: the first line, in the top tenth, set apart from the next.
    if lines[0]["top"] < 0.12 * h and gaps and gaps[0] > gap + 0.8 * height:
        lines, gaps = lines[1:], gaps[1:]
    # The notes: below the last wide gap in the lower half, lines smaller than the body's.
    body = lines
    notes = None
    for i in range(len(gaps) - 1, -1, -1):
        below = lines[i + 1:]
        if lines[i + 1]["top"] < 0.45 * h:
            break
        small = _median([ln["bottom"] - ln["top"] for ln in below])
        if (gaps[i] > gap + 0.6 * height and small < 0.9 * height) or \
                (gaps[i] > gap + 0.25 * height and small < 0.85 * height):
            body = lines[:i + 1]
            notes = lines[i + 1]["top"] / h
            break
    high = high_line = None
    if notes is None:
        for i in range(len(gaps) - 1, 0, -1):
            top = lines[i + 1]["top"]
            if top >= 0.45 * h:
                continue
            if top < 0.2 * h:
                break
            small = _median([ln["bottom"] - ln["top"] for ln in lines[i + 1:]])
            ref = _median([ln["bottom"] - ln["top"] for ln in lines[:i + 1]])
            if gaps[i] > gap + 0.6 * ref and small < 0.85 * ref:
                high, high_line = top / h, small / h
                break
    if len(body) < 2:
        return None
    # Most lines begin at the left edge; verse and quotations stand in from it.
    left = sorted(ln["x0"] for ln in body)[int(0.2 * (len(body) - 1))]
    right = sorted(ln["x1"] for ln in body)[int(0.8 * (len(body) - 1))]
    measure = max(1, right - left)
    # Above the text may stand a masthead, a title, an author: lines in a
    # larger size, centred, or set apart. The text begins below them.
    def display(i: int) -> bool:
        ln = body[i]
        tall = ln["bottom"] - ln["top"] > 1.25 * height
        centred = ln["x0"] - left > 0.08 * measure and right - ln["x1"] > 0.08 * measure
        apart = i + 1 < len(body) and body[i + 1]["top"] - ln["bottom"] > gap + 1.0 * height
        return tall or centred or apart
    # Only where display type stands at the head of the page: a title. Verse
    # or a quotation set off at the top of a page is text.
    first = 0
    big = [i for i, ln in enumerate(body)
           if ln["bottom"] - ln["top"] > 1.6 * height and ln["top"] < 0.6 * h]
    if big:
        first = big[-1] + 1
        while first < len(body) - 2 and display(first):
            first += 1
    body = body[first:]
    def shown(ln: dict) -> bool:
        # Set off: in from the left and short of the right, or in a smaller
        # size and in from the left.
        inset = ln["x0"] - left > 0.6 * height
        short = right - ln["x1"] > 1.5 * height
        small = ln["bottom"] - ln["top"] < 0.8 * height
        return inset and (short or small)
    shows = [shown(ln) for ln in body]
    # A paragraph's last line may be short and a paragraph of one line too:
    # a single line set off between lines of prose is prose.
    for i, d in enumerate(shows):
        if d and not (i > 0 and shows[i - 1]) and not (i + 1 < len(body) and shows[i + 1]):
            near = body[i]["x0"] - left < 3.5 * height
            if near:
                shows[i] = False
    starts, kinds = [], []
    for i, ln in enumerate(body):
        kind = "display" if shows[i] else "para"
        if i == 0:
            starts.append(ln["top"]); kinds.append(kind)
            continue
        prev = body[i - 1]
        apart = ln["top"] - prev["bottom"] > gap + 0.5 * height
        if shows[i]:
            begins = not shows[i - 1] or apart
        else:
            indented = 0.6 * height < ln["x0"] - left < 0.4 * measure
            short_before = not shows[i - 1] and prev["x1"] < right - 4 * height
            begins = indented or apart or short_before or shows[i - 1]
        if begins:
            starts.append(ln["top"]); kinds.append(kind)
    return Frame(left=left / w, right=right / w, top=body[0]["top"] / h,
                 starts=[s / h for s in starts], kinds=kinds, notes=notes,
                 line=_median([ln["bottom"] - ln["top"] for ln in body]) / h,
                 pitch=_median([b["top"] - a["top"] for a, b in zip(body, body[1:])
                                if b["top"] - a["top"] < 2.5 * height]) / h,
                 high=high, high_line=high_line)
