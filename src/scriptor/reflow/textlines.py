"""Printed lines, assembled from the line fragments a backend reports.

A ``Line`` is what the backend saw, not what the typesetter set. Google Books splits
one printed line into several fragments; LuraDocument hands over one fragment per
word. Measured on five sample pages each: Seeck reports 731 lines where 216 are
printed, Origenes 363 for 183, Thil-Lorrain 162 for 130. Only Berliner and Josephus
arrive whole.

Downstream, ``calibrate_threshold`` builds its histogram from line lengths and
``is_prose_page`` measures the dominant width against them. Fed fragments of length
5, 26, 5 and 6, both produce plausible-looking, wrong paragraphs -- and say nothing
about it. Reassembling the printed line is therefore the first thing geometry buys.

**The baseline is the anchor, not the box.** Within one printed line of Seeck p.120
the box top scatters by 2.2 points -- ``'falls'`` at 92.97 against ``'sich'`` at
90.77, because ``falls`` has no ascender -- while the baseline scatters by 0.36.
Clustering on the box tears Seeck into 50 lines where 37 are printed, and leaves
Josephus entirely unclustered (43 for 34).

Columns are not resolved here. Joining across a column gap would be a judgement
about reading order that this module has no basis for. It counts the lines with a
suspiciously wide gap so the caller can say so out loud.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from scriptor.page import Line, PageModel
from scriptor.reflow.columns import Gutter, reading_order
from scriptor.reflow.pagelabel import decode_label

# Points. Fragments of one printed line scatter by ~0.4pt on the baseline. Two
# points is already too generous: on the baseline it merges two real lines of Seeck
# (35 clusters where 37 are printed).
BASELINE_TOLERANCE = 1.0

# A horizontal gap this wide, relative to the page, is more likely a column boundary
# than a word space. The topmost and bottommost printed lines are exempt: a running
# head and its folio gape 84pt at 332pt page width in Zuckerman -- 25.3 % -- and
# that is not a column break.
WIDE_GAP_FRACTION = 0.33


@dataclass
class Reconstruction:
    lines: list[str]
    measured: bool          # True: assembled from baselines. False: passed through.
    wide_gap_lines: int     # printed lines holding a suspiciously wide gap
    sizes: list[float | None] = None    # dominant size per printed line, parallel to ``lines``
    indents: list[float | None] = None  # left edge (x0) per printed line, parallel to ``lines``
    # Characters at the head of the line the typesetter set apart (bold or
    # italic). A run-in heading is exactly that: "3.2.1 Lexical Search (Grep)."
    # in italics, the prose of the same printed line in roman.
    emphases: list[int] = None
    line_numbers: int = 0   # an edition's marginal line count, dropped (see there)
    rejoined: int = 0       # fragments put back on a line the baseline scatter split

    def __post_init__(self) -> None:
        if self.sizes is None:
            self.sizes = [None] * len(self.lines)
        if self.indents is None:
            self.indents = [None] * len(self.lines)
        if self.emphases is None:
            self.emphases = [0] * len(self.lines)


@dataclass(frozen=True)
class PageLines:
    """A page's body lines with what was measured on each, the four columns
    kept parallel: from the note cut to the indent marks, the reflow edits
    lines while sizes, left edges and emphasis still have to name the line
    they were measured on. Each operation changes all four together.

    A line the measurement does not reach (the peeled label tail behind a
    note cut, a joined reference entry) carries None, and no emphasis.
    """
    lines: list[str]
    sizes: list[float | None]
    indents: list[float | None]
    emphases: list[int]

    @classmethod
    def body(cls, rec: Reconstruction, split, lines: list[str]) -> "PageLines":
        """The page's body ``lines`` with the measurements of ``rec``: those
        of the lines a note cut (``split``, None where nothing was cut) left
        at their source index, none for the rest."""
        if not split:
            return cls(lines, list(rec.sizes), list(rec.indents), list(rec.emphases))
        tail = len(split.body) - split.split_at
        return cls(
            lines,
            rec.sizes[: split.split_at] + [None] * tail,
            rec.indents[: split.split_at] + [None] * tail,
            rec.emphases[: split.split_at] + [0] * tail,
        )

    def replaced(self, lines: list[str], sizes: list[float | None],
                 indents: list[float | None]) -> "PageLines":
        """New lines with their sizes and edges. The emphasis is read only
        while the lines are the printed ones, so the new lines carry none."""
        return PageLines(lines, sizes, indents, [0] * len(lines))

    def drop_front(self, k: int) -> "PageLines":
        """Without the first ``k`` lines (a heading cut off the body)."""
        return PageLines(self.lines[k:], self.sizes[k:], self.indents[k:],
                         self.emphases[k:])


def _passthrough(page: PageModel) -> Reconstruction:
    return Reconstruction(
        lines=[line.text for line in page.lines],
        measured=False,
        wide_gap_lines=0,
        sizes=[line.size for line in page.lines],
        indents=[line.box.x0 if line.box else None for line in page.lines],
    )


def _cluster_size(cluster: list[Line]) -> float | None:
    """The dominant size of a printed line, weighted by character count.

    Same rule as ``Line.size``, applied across the fragments of one cluster: a
    short bold run must not drag the whole line to its size. Ties go to the
    larger size, so the result does not depend on iteration order.
    """
    weights: dict[float, int] = {}
    for line in cluster:
        for span in line.spans:
            if span.size is None:
                continue
            weights[span.size] = weights.get(span.size, 0) + len(span.text)
    if not weights:
        return None
    return max(weights.items(), key=lambda kv: (kv[1], kv[0]))[0]


def _emphasis_run(cluster: list[Line]) -> int:
    """Characters at the head of the printed line set in bold or italic.

    Counted over the cluster in reading order and stopped at the first roman
    span, because what matters is the *head* of the line: an italic work title
    in the middle of a sentence says nothing about the line's role.
    """
    run = 0
    for i, line in enumerate(cluster):
        if i:
            # The space assembly puts between two fragments belongs to the run,
            # or a heading handed over as "2.3" + "Tool-Calling Architectures"
            # would be cut one character short of its own last letter.
            run += 1
        for span in line.spans:
            if not (span.bold or span.italic):
                return run
            run += len(span.text)
    return run


# Characters a line needs before its box shape means anything. A single glyph is
# taller than it is wide in most faces, and says nothing about its direction.
SIDEWAYS_MIN_CHARS = 4

# How much taller than wide. Merely taller is not enough: Zuckerman p.399 carries
# an OCR scrap, "•־־׳־ 399", in a box 24pt wide and 30pt tall, and treating that
# as a stamp lifts it into the text the label detection had been dropping it from.
# A stamp runs down the margin — arXiv's is thirteen times taller than it is wide.
SIDEWAYS_RATIO = 3.0


def _sideways(line: Line) -> bool:
    """Is this line set across the page rather than along it?

    Measured, not declared: the backend reports no direction, but 40 characters
    in a box 27pt wide and 353pt tall can only be running down the margin.
    """
    if line.box is None or len(line.text.strip()) < SIDEWAYS_MIN_CHARS:
        return False
    width = line.box.x1 - line.box.x0
    return width > 0 and (line.box.y1 - line.box.y0) / width >= SIDEWAYS_RATIO


# An edition counts its lines in the margin, every fifth or tenth: Fuhrmann's
# Constitutum Constantini, reprinted in Fried's Donation of Constantine, sets
# "30" / "35" / … beside the text, left on the verso and right on the recto.
# Read along, each number lands in the line it stands beside ("ab omni-" /
# "30 bus Satanae" became "omni30 bus"). It is a count of the page's lines, not
# of the text, and it goes; how many went is reported. A count by one -- a
# lawbook's marginal paragraph numbers, which a citation names -- is not one.
LINE_NUMBER_STEPS = (5, 10)
LINE_NUMBER_MIN_RUN = 3


def _margin_line_numbers(lines: list[Line], tolerance: float) -> set[int]:
    """Indices of the fragments that are an edition's line count in the margin.

    A fragment that is a number, outside the type area -- left of every line of
    text or right of it -- and beside a line of text, on its baseline. Down the
    page they count up in a constant step of five or ten, each a multiple of the
    step; the folio, also a number outside the type area, breaks the step and
    stays. Fewer than three say too little.
    """
    text = [ln for ln in lines if any(c.isalpha() for c in ln.text)]
    if not text:
        return set()
    left = min(ln.box.x0 for ln in text)
    right = max(ln.box.x1 for ln in text)
    found: set[int] = set()
    for outside in (lambda ln: ln.box.x1 < left, lambda ln: ln.box.x0 > right):
        cands = sorted(
            (ln.baseline, int(ln.text.strip()), i) for i, ln in enumerate(lines)
            if ln.text.strip().isdigit() and len(ln.text.strip()) <= 4 and outside(ln)
            and any(abs(o.baseline - ln.baseline) <= tolerance for o in text)
        )
        start = 0
        while start < len(cands):
            end = start + 1
            step = cands[end][1] - cands[start][1] if end < len(cands) else 0
            while (end < len(cands) and cands[end][1] - cands[end - 1][1] == step):
                end += 1
            run = cands[start:end]
            if (step in LINE_NUMBER_STEPS and len(run) >= LINE_NUMBER_MIN_RUN
                    and all(value % step == 0 for _b, value, _i in run)):
                found.update(i for _b, _v, i in run)
            start = max(end - 1, start + 1)
    return found


def _split_margin_folio(clusters: list[list[Line]]) -> list[list[Line]]:
    """Take a folio set in the margin beside the last line of text off that line.

    Beck sets Fried's *Karl der Große* that way: the page number stands in the
    outer margin on the baseline of the last line of text, the running title on
    a line of its own below it. Clustered on the baseline, the number became the
    line's last word on the recto and its first on the verso ("Austra- 35",
    "Rom-" / "36 gründer" read as "Rom36 gründer"), the label detection never
    saw it, and 87 % of the volume's pages went unattested. Where the text stops
    short of the foot, the same number already stands alone and was read.

    Taken off, it becomes a printed line of its own right after the line it
    stood beside, which is the order a short page already gives: the label
    detection decides what it is, and a number it refuses goes back into the
    text as before. Narrow on purpose: a lone label, the outermost fragment of
    the last line in the body's type size, that line on the block's leading,
    the number wholly outside the area that size covers and the only one there
    on the page. A table's last cell stands inside that area; a contents page
    has a number out there on every line; a running footer stands off the
    block; a marginal paragraph number beside any other line is not touched.
    """
    sized = [(ln, ln.size) for cluster in clusters for ln in cluster
             if ln.size is not None and any(c.isalpha() for c in ln.text)]
    if not sized:
        return clusters
    weights: dict[float, int] = {}
    for ln, size in sized:
        weights[size] = weights.get(size, 0) + len(ln.text)
    body = max(weights.items(), key=lambda kv: (kv[1], kv[0]))[0]
    in_body = [ln for ln, size in sized if abs(size - body) <= MARGIN_FOLIO_SIZE_SLACK]
    left = min(ln.box.x0 for ln in in_body)
    right = max(ln.box.x1 for ln in in_body)

    body_ids = {id(ln) for ln in in_body}
    last = max((i for i, cluster in enumerate(clusters)
                if any(id(ln) in body_ids for ln in cluster)), default=None)
    if last is None or len(clusters[last]) < 2:
        return clusters

    def outside(ln: Line) -> bool:
        return ln.box.x1 < left or ln.box.x0 > right

    # A contents page sets every entry's number past its short titles: there
    # each line has one, and the last is no folio (Bauer, Carlomagno).
    numbers = [ln for cluster in clusters for ln in cluster
               if decode_label(ln.text) is not None and outside(ln)]
    if len(numbers) != 1:
        return clusters
    cluster = clusters[last]
    # The line beside it is a line of the text block: it keeps the block's
    # leading. A running footer stands apart from the block, and its folio
    # belongs to it -- Wolf's "# 16 Die Babenberger … 482", Ando's "idols and
    # their critics 39" are read as one furniture line downstream.
    # Measured above the line, or on a plate with two lines of caption the
    # footer's own distance is half the sample.
    above = clusters[:last]
    grid = sorted(b[0].baseline - a[0].baseline
                  for a, b in zip(above, above[1:])
                  if any(id(ln) in body_ids for ln in a)
                  and any(id(ln) in body_ids for ln in b)
                  and b[0].baseline > a[0].baseline)
    if len(grid) < MARGIN_FOLIO_MIN_GRID:
        return clusters
    leading = grid[len(grid) // 2]
    if leading > MARGIN_FOLIO_MAX_LEADING * body:
        # Not a block of text: the rows of Wolf's genealogical tables stand
        # forty points apart, and the footer under them looks like one more.
        return clusters
    if cluster[0].baseline - clusters[last - 1][0].baseline > MARGIN_FOLIO_LEADING * leading:
        return clusters
    text = [ln for ln in cluster if ln is not numbers[0]]
    if numbers[0] is cluster[0] or numbers[0] is cluster[-1]:
        return clusters[:last] + [text] + clusters[last + 1:] + [[numbers[0]]]
    return clusters


# Points. Fragments of the body's type size vary by a tenth of a point where a
# producer scales justified lines (Fried: 9.9 and 10.1 beside 10.0).
MARGIN_FOLIO_SIZE_SLACK = 0.5
# How far below the line before it the line beside the folio may stand, in
# the page's leading: a line of the block keeps it (Fried: 13.85pt each).
MARGIN_FOLIO_LEADING = 1.25
MARGIN_FOLIO_MIN_GRID = 3
# A text block's leading, in its type size: Fried sets 10 on 13.85.
MARGIN_FOLIO_MAX_LEADING = 2.0


def _has_wide_gap(cluster: list[Line], threshold: float) -> bool:
    return any(
        b.box.x0 - a.box.x1 > threshold for a, b in zip(cluster, cluster[1:])
    )


def _cluster(lines: list[Line], tolerance: float) -> list[list[Line]]:
    """The printed lines of one block, in reading order."""
    clusters = _cluster_counted(lines, tolerance)[0]
    return clusters


def _cluster_counted(lines: list[Line], tolerance: float) -> tuple[list[list[Line]], int]:
    """``_cluster``, with the number of scattered fragments put back."""
    ordered = sorted(lines, key=lambda line: (line.baseline, line.box.x0))

    clusters: list[list[Line]] = []
    for line in ordered:
        if clusters and line.baseline - clusters[-1][0].baseline <= tolerance:
            clusters[-1].append(line)
        else:
            clusters.append([line])

    clusters, rejoined = _rejoin_scattered(clusters, _sizes_measured(lines))
    clusters = _join_raised_numbers(clusters)
    for cluster in clusters:
        cluster.sort(key=lambda line: line.box.x0)
    return clusters, rejoined


# Fractions of the type size (em). The OCR layer of a scan sets each word on a
# baseline of its own: within one printed line of Costa-Lima's JSTOR offprint
# they scatter by up to 0.3 em, while the next line stands at least 0.8 em below
# (measured over all 34 pages: nothing between 0.4 and 0.8). Two lines of one
# size cannot stand closer than that without their letters colliding, so half
# an em is the line's own scatter and not the next line.
SCATTER_MAX_EM = 0.5
# OCR word boxes carry their trailing space and loose edges: neighbours on one
# line overlap by up to 1.3 em there. Two printed lines overlap by the measure.
SCATTER_OVERLAP_EM = 1.5
SCATTER_COVER = 0.8
# A fragment of the same line abuts its neighbour, a word space at most; one
# standing further off is something else beside the text (a marginal note, a
# caption, a cell). OCR word boxes are tight in one scan and loose in the next,
# so the space is allowed a full em.
SCATTER_GAP_EM = 1.0
# Sizes within 5 %: what a backend reports for one face, rounded.
SCATTER_SAME_SIZE = 0.95
# Where the sizes are noise, only a gross difference counts: a decorative
# initial of 330pt over a line of 10pt.
SCATTER_NOISY_SIZE = 0.6
# A page sets its text in a few sizes; born-digital or not, its two commonest
# hold most of the characters (over half on every page of the test set). Some
# OCR layers report a size per word, read off the word's box: on Partner's
# Murdered Magicians the two commonest hold 8 to 17 % of a page. There the size
# says nothing about which line a word stands in.
SIZES_MEASURED_SHARE = 1 / 3


def _sizes_measured(lines: list[Line]) -> bool:
    """Do the sizes on these lines name typefaces, or scatter word by word?"""
    weights: dict[float, int] = {}
    for line in lines:
        for span in line.spans:
            if span.size:
                key = round(span.size, 1)
                weights[key] = weights.get(key, 0) + len(span.text.strip())
    total = sum(weights.values())
    if not total:
        return True
    top = sorted(weights.values(), reverse=True)[:2]
    return sum(top) / total >= SIZES_MEASURED_SHARE


def _rejoin_scattered(clusters: list[list[Line]],
                      sizes_measured: bool = True) -> tuple[list[list[Line]], int]:
    """Fragments of one printed line that the baseline split, joined again.

    Clustered on a fixed tolerance, a line whose words scatter on the baseline
    falls apart into two or three "lines" one or two points apart, each holding
    every other phrase. Read in that order, the sentence is cut up and pasted
    back together within its paragraph ("galloping horses, is how one's ideas
    have been moans, mess, and death?"), and nothing on the page says so.

    The page shows which clusters are one line: they are set in the same size
    (where the page's sizes mean anything, see ``_sizes_measured``), stand less
    than half an em apart on the baseline, abut each other and do not overlap
    beyond the slack of a word box. Anything else stays apart.
    """
    out: list[list[Line]] = []
    rejoined = 0
    for cluster in clusters:
        if out and _same_line(out[-1], cluster, sizes_measured):
            out[-1].extend(cluster)
            rejoined += len(cluster)
        else:
            out.append(list(cluster))
    return out, rejoined


def _same_line(a: list[Line], b: list[Line], sizes_measured: bool = True) -> bool:
    sa, sb = _cluster_size(a), _cluster_size(b)
    # One line is set in one size. A caption in 8.5pt beside a line of 10pt
    # text stands as close on the baseline, and is not that line.
    same = SCATTER_SAME_SIZE if sizes_measured else SCATTER_NOISY_SIZE
    if not sa or not sb or min(sa, sb) < same * max(sa, sb):
        return False
    em = max(sa, sb)
    if b[0].baseline - min(ln.baseline for ln in a) > SCATTER_MAX_EM * em:
        return False
    for x in a:
        for y in b:
            overlap = min(x.box.x1, y.box.x1) - max(x.box.x0, y.box.x0)
            narrower = min(x.box.x1 - x.box.x0, y.box.x1 - y.box.x0)
            # Neighbours share the slack of their boxes; a fragment lying
            # mostly on another is a glyph set over it (an ornament, a
            # second layer), not the next word.
            if overlap > SCATTER_OVERLAP_EM * em or overlap > SCATTER_COVER * narrower:
                return False
    # Read along the line, wherever a fragment of one cluster meets a fragment
    # of the other, the two abut.
    side = {id(ln): k for k, cluster in enumerate((a, b)) for ln in cluster}
    row = sorted(a + b, key=lambda ln: ln.box.x0)
    return all(
        q.box.x0 - p.box.x1 <= SCATTER_GAP_EM * em
        for p, q in zip(row, row[1:])
        if side[id(p)] != side[id(q)]
    )


_LONE_NUMBER = re.compile(r"^\d{1,4}$")


def _join_raised_numbers(clusters: list[list[Line]]) -> list[list[Line]]:
    """A number set raised beside its line, put back on that line.

    A typesetter who raises a note's number before the note -- MDPI's journals
    set it in 6pt against 8pt note text, three points above the note's
    baseline -- hands over a fragment with a baseline of its own. Clustered on
    the baseline, the number becomes a line of its own, the note loses the
    number that opens it, and the whole apparatus goes unread.

    The page shows where such a number belongs: it is smaller than the line
    beside it, its box overlaps that line's box, its baseline stands above the
    line's by less than its own height (raised, not a line of its own), and it
    stands outside the line, to its left or to its right. The line it belongs
    to is the next one down -- a raised figure sits above the baseline of its
    own line, never below the one before. A number that satisfies all of this
    is joined; anything else stays as clustered.
    """
    from scriptor.page import RAISED_MAX_RATIO

    out: list[list[Line]] = []
    k = 0
    while k < len(clusters):
        cluster = clusters[k]
        nxt = clusters[k + 1] if k + 1 < len(clusters) else None
        if nxt is not None and len(cluster) == 1 and _raised_beside(cluster[0], nxt, RAISED_MAX_RATIO):
            out.append(nxt + cluster)
            k += 2
            continue
        out.append(cluster)
        k += 1
    return out


def _raised_beside(num: Line, line: list[Line], ratio: float) -> bool:
    if not _LONE_NUMBER.match(num.text.strip()) or num.size is None:
        return False
    size = _cluster_size(line)
    if size is None or num.size > size * ratio:
        return False
    baseline = min(ln.baseline for ln in line)
    height = num.box.y1 - num.box.y0
    top = min(ln.box.y0 for ln in line)
    left, right = min(ln.box.x0 for ln in line), max(ln.box.x1 for ln in line)
    return (0 < baseline - num.baseline < height
            and num.box.y1 > top
            and (num.box.x1 <= left or num.box.x0 >= right))


def reconstruct(
    page: PageModel,
    *,
    tolerance: float = BASELINE_TOLERANCE,
    gutter: Gutter | None = None,
) -> Reconstruction:
    """Group the fragments of ``page`` into printed lines.

    With a ``gutter`` the page is cut into column blocks first and each block is
    clustered on its own, because two columns share one baseline grid: clustering
    across the lane would join the left column's line to the right column's.
    """
    if not page.lines:
        return _passthrough(page)
    if any(line.baseline is None or line.box is None for line in page.lines):
        # A half-measured page stays untouched: sorting the lines that do carry a
        # baseline would move the ones that do not to an arbitrary place.
        return _passthrough(page)

    # Lines set across the page — arXiv's margin stamp, a rotated plate caption —
    # carry a baseline that puts them in the middle of a paragraph. They are read
    # ahead of the page instead of inside it; deleting them would lose what they
    # say. Ahead, not after, because the foot of the page is where the printed
    # page number sits, and that number is the citation: a stamp behind it takes
    # the last line the label detection looks at.
    upright = [ln for ln in page.lines if not _sideways(ln)]
    sideways = [ln for ln in page.lines if _sideways(ln)]
    counted = _margin_line_numbers(upright, tolerance)
    upright = [ln for i, ln in enumerate(upright) if i not in counted]
    page = PageModel(
        index=page.index, lines=upright, width=page.width, height=page.height,
        source=page.source, label=page.label,
    )

    blocks = reading_order(page, gutter) if gutter is not None else [page.lines]
    if sideways:
        blocks = [[ln] for ln in sideways] + blocks
    clusters, rejoined = [], 0
    for block in blocks:
        found, n = _cluster_counted(block, tolerance)
        clusters += found
        rejoined += n
    clusters = _split_margin_folio(clusters)

    threshold = (page.width or 0.0) * WIDE_GAP_FRACTION
    inner = clusters[1:-1] if len(clusters) > 2 else []
    wide_gap_lines = (
        sum(1 for cluster in inner if _has_wide_gap(cluster, threshold))
        if threshold
        else 0
    )

    # Cells sit on a grid the page holds over several rows; that grid only exists
    # while the fragments still carry their boxes, so tables are folded here.
    from scriptor.reflow.tables import fold_tables

    rows = [[(line.box.x0, line.text) for line in cluster] for cluster in clusters]
    lines, sizes, indents, emphases = fold_tables(
        rows,
        [" ".join(line.text for line in cluster) for cluster in clusters],
        [_cluster_size(cluster) for cluster in clusters],
        [cluster[0].box.x0 for cluster in clusters],
        [_emphasis_run(cluster) for cluster in clusters],
    )

    return Reconstruction(
        lines=lines,
        measured=True,
        wide_gap_lines=wide_gap_lines,
        sizes=sizes,
        indents=indents,
        emphases=emphases,
        line_numbers=len(counted),
        rejoined=rejoined,
    )


@dataclass(frozen=True)
class EdgeLine:
    """The outermost printed line of a page, with the place it holds.

    The folio is the one thing on a page whose *position* is the evidence. A
    volume prints it at the same height on every page, and that height is what
    lets a wider reading be risked on lines the narrow one refuses -- "XII" is a
    page number at the top of a Themistios page and a division number anywhere
    else in the book.

    ``height`` is the baseline as a fraction of the page height, because
    absolute points say nothing across volumes: an A4 reprint and an octavo put
    their folios in the same place and at different coordinates.
    """

    edge: str            # "top" | "bottom"
    text: str
    height: float        # baseline / page height; 0.0 at the top of the page
    x0: float
    x1: float
    size: float | None


def edge_lines(page: PageModel, *, tolerance: float = BASELINE_TOLERANCE
               ) -> list[EdgeLine]:
    """The topmost and bottommost printed line of ``page``.

    Assembled the same way the body is (fragments clustered on the baseline), or
    "XVIII" and "INTRODUZIONE" arrive as two lines and the folio is legible in
    neither. Lines set across the page are left out: a margin stamp carries a
    baseline that would make it the top of the page.

    Empty where nothing was measured -- the bare TXT path has no geometry, and a
    witness that reasons about place has nothing to say there.
    """
    if not page.height:
        return []
    measured = [ln for ln in page.lines
                if ln.baseline is not None and ln.box is not None
                and ln.text.strip() and not _sideways(ln)]
    if not measured:
        return []

    clusters = sorted(_cluster(measured, tolerance),
                      key=lambda c: c[0].baseline)

    def edge_of(cluster, edge: str) -> EdgeLine:
        ordered = sorted(cluster, key=lambda ln: ln.box.x0)
        return EdgeLine(
            edge=edge,
            text=" ".join(ln.text for ln in ordered).strip(),
            height=cluster[0].baseline / page.height,
            x0=min(ln.box.x0 for ln in ordered),
            x1=max(ln.box.x1 for ln in ordered),
            size=_cluster_size(cluster),
        )

    if len(clusters) == 1:
        # One line is one witness. Which edge it belongs to is decided by where
        # it sits: a page holding nothing but its folio is a real case (a blank
        # verso between chapters), and calling that line both edges would let a
        # single page appear to speak twice.
        only = clusters[0]
        edge = "top" if only[0].baseline / page.height < 0.5 else "bottom"
        return [edge_of(only, edge)]
    return [edge_of(clusters[0], "top"), edge_of(clusters[-1], "bottom")]


def _text_under(page: PageModel, box: Box) -> str:
    """The text whose spans sit inside ``box``, in reading order.

    By the middle of each span, not by overlap: a link rectangle is drawn snugly
    around what it makes clickable, and a span that merely grazes its edge
    belongs to the neighbour.
    """
    parts: list[tuple[float, str]] = []
    for line in page.lines:
        for span in line.spans:
            if span.box is None:
                continue
            cx = (span.box.x0 + span.box.x1) / 2
            cy = (span.box.y0 + span.box.y1) / 2
            if box.x0 <= cx <= box.x1 and box.y0 <= cy <= box.y1:
                parts.append((span.box.x0, span.text))
    return " ".join(text for _x, text in sorted(parts)).strip()


def linked_lines(page: PageModel) -> list[tuple[int, str]]:
    """``(target, reference)`` for the page reference of each linked line.

    A contents entry is linked in pieces. Josephus and Jesus makes each entry
    three links pointing at the same page -- the chapter number at the left
    margin, the title beside it, the printed page at the right (x = 367 of a
    442pt page). Libros makes the whole entry one link, number included. Both
    are answered by the same rule: **per printed line, the rightmost link is the
    page reference**, and what its own rectangle covers is what it says.

    That rule is what keeps the chapter number out. "1." is a link too, points
    at the same page, and reads as a bare numeral -- taking it would have every
    chapter opening claim to be page 1. It is never the rightmost.
    """
    if not page.links:
        return []
    measured = [ln for ln in page.lines
                if ln.baseline is not None and ln.box is not None]
    if not measured:
        return []

    # The baseline is the anchor, not the box -- the same rule the assembly
    # above follows, and here it is what keeps a single tall box from swallowing
    # the page. Josephus and Jesus has a cluster whose box union runs from y=185
    # to y=478 of a 660pt page; matching links by box overlap gave that one row
    # 28 of the page's 55 links and lost every contents entry behind it.
    baselines = [cluster[0].baseline
                 for cluster in _cluster(measured, BASELINE_TOLERANCE)]

    # A link rectangle is drawn around the text it makes clickable, so that
    # text's baseline lies inside it. Where several do -- a generous rectangle
    # reaching into the neighbouring line -- the nearest to the middle wins.
    per_row: dict[int, list] = {}
    for link in page.links:
        middle = (link.box.y0 + link.box.y1) / 2
        inside = [(abs(b - middle), i) for i, b in enumerate(baselines)
                  if link.box.y0 <= b <= link.box.y1]
        if inside:
            per_row.setdefault(min(inside)[1], []).append(link)

    out: list[tuple[int, str]] = []
    for i in sorted(per_row):
        rightmost = max(per_row[i], key=lambda l: (l.box.x1, l.box.x0))
        text = _text_under(page, rightmost.box)
        if text:
            out.append((rightmost.target, text))
    return out


# A first-line paragraph indent, relative to the page's stable left edge. The
# edge itself scatters by ~0.3pt (OCR boxes), so the band starts well above
# that; a centred heading or a deep quotation sits far beyond it and is not a
# paragraph start. Zuckerman indents by ~8.8pt.
INDENT_MIN = 4.0
INDENT_MAX = 18.0
# Two lines this close share one indent. A first-line indent is followed by a
# line on the edge; a run of full lines on the same indent is a block quotation,
# and only its first line opens a paragraph (McNamara sets its quotations 15pt
# in, exactly where its paragraphs start, and every line came out a paragraph).
SAME_INDENT = 1.0
# ... but only where the line above runs full: this share of the page's lines
# on the edge. A short line on the indent is a verse (Bauer quotes Goethe) or a
# paragraph of one line ("The clues to this problem are the following:",
# Zuckerman), and the next indented line opens a paragraph as before.
FULL_LINE = 0.8
# Nor where it has closed a sentence or a clause: a list on the indent sets
# one item to a line ("4. to allow Guifred to open a gate ... wherever he
# wishes;", Zuckerman), and a quotation split there still splits no sentence.
_CLOSED = re.compile(r"[.:;!?][\"'’”»)\]]*$")
# Lines that must sit on the modal edge before it counts as stable.
EDGE_MIN_LINES = 5


def mark_indent_breaks(
    lines: list[str], indents: list[float | None]
) -> list[str]:
    """Insert a blank line before each line that starts with a paragraph indent.

    The blank line is the same signal ``parse_page``/merge already read as a
    paragraph end, so the geometry flows through the existing seam. Only added
    when the page has a stable left edge, the offset falls inside the indent
    band, the previous line does not end in a line-break hyphen — a
    continuation of a hyphenated word can never start a paragraph — and the
    previous line is not a full line on the same indent: that is a quotation
    going on.
    """
    if len(lines) != len(indents):
        return lines
    edge_counts: dict[int, int] = {}
    for x in indents:
        if x is not None:
            edge_counts[round(x)] = edge_counts.get(round(x), 0) + 1
    if not edge_counts:
        return lines
    edge, count = max(edge_counts.items(), key=lambda kv: (kv[1], -kv[0]))
    if count < EDGE_MIN_LINES:
        return lines

    on_edge = sorted(len(line.rstrip()) for line, x in zip(lines, indents)
                     if x is not None and round(x) == edge)
    full = FULL_LINE * on_edge[len(on_edge) // 2]

    out: list[str] = []
    for i, (line, x) in enumerate(zip(lines, indents)):
        if (
            x is not None
            and INDENT_MIN <= x - edge <= INDENT_MAX
            and not (i > 0 and lines[i - 1].rstrip().endswith("-"))
            and not (i > 0 and indents[i - 1] is not None
                     and abs(indents[i - 1] - x) <= SAME_INDENT
                     and len(lines[i - 1].rstrip()) >= full
                     and not _CLOSED.search(lines[i - 1].rstrip()))
        ):
            out.append("")
        out.append(line)
    return out
