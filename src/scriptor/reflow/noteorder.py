"""The note order of a volume: how it counts its notes, and the note numbers
the text layer misread, read against that count.

A volume counts its notes up by one -- through the whole book, through each
part or chapter, or on each page anew. The text layer reads the numbers one by
one and misreads some: a font whose 3 the digitiser took for an 8 turns 301 to
337 into "801" to "887", page after page. Read one at a time, "801" is a note
of its own; read against the count, it is note 301 -- the page before ended
with 300, the page after goes on with 322.

So the numbers are read once more, all of them in order, as one alignment:

* each number is kept, or read as one digit changed (from two digits on: a
  single digit is a fragment of too many numbers to say anything), or left out
  of the count (a year that opened a line, a stray);
* the count rises by one; a note the count passes over costs a little (its
  definition was unreadable), a change costs more, leaving a number out more
  again;
* the count may start again at 1 to 3 -- a new part, a new chapter, a new page.

Dynamic programming, so the result is the same on every run. A change the
volume makes often (in the first reading, the same digit taken for the same
other digit in a good share of all changes) is cheaper the second time: the
guard is the volume's own habit, never a threshold read off one book.

A change is made only where the count holds, every guard read off the volume
itself:

* never into a number read on the same page or the next (notes listed out of
  order, "23" before "22", are two notes read right);
* only on the running text, never on an apparatus (an index that cites "n 28");
* only between two numbers read as they stand, with the count between them
  filled but for a quarter (a list numbered through, of which a few entries
  were read as notes, has its anchors far apart);
* nowhere in a volume whose numbers fall outside any count more than one time
  in seven: its notes are half noise, and the run log says so.

A jump in the count costs no more than a new start, so a count that goes on
from a higher number is kept; a misread page loses because the count comes
back below it.

What is changed is the number of a definition and, on the same page, the
marker that carries it; a definition whose marker was left in the text as a
bare number is looked for once more under its right number. Nothing else
moves.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from scriptor.reflow.footnotes import RESTART_MAX, NoteNo, substitute_markers
from scriptor.reflow.regions import APPARATUS

GAP = 0.5        # a note the count passes over
CHANGE = 1.0     # a number read with one digit wrong
HABIT = 0.4      # ... where the volume makes that misreading often
DROP = 2.0       # a number left out of the count
RESTART = 3.0    # the count starts again
# A jump costs at most this: past it, a count that goes on from a higher
# number (an essay continuing an older numbering, pages missing from a scan) is
# cheaper kept than renumbered. A misread page still loses, because the count
# comes back below it.
JUMP = RESTART
# Read against a count only where the count holds: where more of the numbers
# than this fall outside it, the volume's numbers are too irregular -- a scan
# whose notes are half noise -- and nothing is changed.
MAX_OUTSIDE = 1 / 7
# A changed number must lie in a dense count: the numbers kept before and
# after it at most this far away.
NEAR = 3
# A misreading is the volume's habit where it makes at least this many of the
# changes of the first reading, and at least this share of them.
HABIT_MIN = 5
HABIT_SHARE = 0.2
MAX_STATES = 300

_MARKER_RE = re.compile(r"\[(\d{1,4})\]")


@dataclass
class NoteOrder:
    """What the alignment found. ``restarts`` are page positions where the
    count began again; ``changes`` maps a page position to {read: number}."""

    reads: int = 0
    restarts: list[int] = field(default_factory=list)
    changes: dict[int, dict[int, int]] = field(default_factory=dict)
    dropped: list[tuple[int, int]] = field(default_factory=list)
    habits: Counter = field(default_factory=Counter)
    irregular: bool = False


def _variants(num: int) -> list[int]:
    """Every number that differs from ``num`` in one digit, as long as it."""
    s = str(num)
    if len(s) < 2:
        return []
    out = []
    for i, d in enumerate(s):
        for r in "0123456789":
            if r == d or (i == 0 and r == "0"):
                continue
            out.append(int(s[:i] + r + s[i + 1:]))
    return out


def _habitual(num: int, habits: set[tuple[str, str]]) -> list[int]:
    """Numbers two digits away from ``num``, both misreadings the volume's
    habit: "808" for 303 where the 3 was taken for an 8 again and again."""
    s = str(num)
    out = []
    for i in range(len(s)):
        for j in range(i + 1, len(s)):
            for a in "0123456789":
                for b in "0123456789":
                    if (s[i], a) in habits and (s[j], b) in habits and not (i == 0 and a == "0"):
                        out.append(int(s[:i] + a + s[i + 1:j] + b + s[j + 1:]))
    return out


def _pair(read: int, num: int) -> tuple[str, str] | None:
    """The digit read and the digit meant, where they differ in one place."""
    a, b = str(read), str(num)
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    return diff[0] if len(a) == len(b) and len(diff) == 1 else None


def _align(reads: list[int], habits: set[tuple[str, str]],
           taken: list[set[int]] | None = None) -> list[tuple[int | None, bool]]:
    """For each read number: the number of the count it is (None where it is
    left out), and whether the count started again there. ``taken[i]`` are
    numbers read on the page of read ``i`` and its neighbours: a read is never
    changed into one of them -- notes a page lists out of order ("23", "22")
    are two notes read right, not two misread."""
    # state: last number of the count -> (cost, back pointer)
    states: dict[int, tuple[float, tuple | None]] = {0: (0.0, None)}
    for i, read in enumerate(reads):
        nxt: dict[int, tuple[float, tuple | None]] = {}
        near = taken[i] if taken else set()

        def offer(value, cost, back):
            if value not in nxt or cost < nxt[value][0]:
                nxt[value] = (cost, back)

        options = [(read, 0.0)] + [
            (v, HABIT if _pair(read, v) in habits else CHANGE) for v in _variants(read)
            if v not in near
        ] + [(v, 2 * HABIT) for v in _habitual(read, habits) if v not in near]
        for last, (cost, back) in states.items():
            offer(last, cost + DROP, (last, back, None, False))
            for value, price in options:
                if last == 0:
                    # The first number sets the count: a part, a chapter, an
                    # offprint may begin in the middle of it.
                    offer(value, cost + price, (last, back, value, False))
                elif value > last:
                    offer(value, cost + price + min(GAP * (value - last - 1), JUMP),
                          (last, back, value, False))
                elif value <= RESTART_MAX:
                    offer(value, cost + price + RESTART + GAP * (value - 1),
                          (last, back, value, True))
        states = dict(sorted(nxt.items(), key=lambda kv: kv[1][0])[:MAX_STATES])
    _last, (_cost, back) = min(states.items(), key=lambda kv: kv[1][0])
    out: list[tuple[int | None, bool]] = []
    while back is not None:
        _prev, back, value, restart = back
        out.append((value, restart))
    return out[::-1]


def _dense(reads: list[int], values: list[int | None], result: list, i: int) -> bool:
    """Is read ``i`` changed inside a count that holds? Between the nearest
    numbers before and after it that were read as they stand (anchors, in the
    same run), the count must be filled but for a quarter of it (at least
    ``NEAR`` - 1 gaps: notes whose definitions were not read). A list
    whose entries are sparse (a bibliography numbered through, read as notes
    here and there) has its anchors far apart and stays as read; one change
    must not pull the next after it."""
    def anchored(j):
        return values[j] is not None and values[j] == reads[j]

    lo = hi = None
    for j in range(i - 1, -1, -1):
        if anchored(j):
            lo = j
            break
        if result[j + 1][1]:
            break                      # the run began after j
    for j in range(i + 1, len(values)):
        if result[j][1]:
            break                      # the next run
        if anchored(j):
            hi = j
            break
    if lo is None or hi is None:
        return False                   # held on one side only: say nothing
    first = lo + 1 if lo is not None else next(
        j for j in range(i, -1, -1) if j == 0 or result[j][1])
    last = hi - 1 if hi is not None else i
    filled = sum(values[j] is not None for j in range(first, last + 1))
    low = values[lo] if lo is not None else values[first] - 1
    high = values[hi] if hi is not None else values[last] + 1
    span = high - low - 1
    return filled >= span - max(NEAR - 1, span // 4)


def read_order(pages: list) -> NoteOrder:
    """Align every footnote number of ``pages``, in reading order."""
    where: list[tuple[int, int]] = []
    for pos, page in enumerate(pages):
        # The running text only: an index that cites "n 28" counts nothing.
        if page.mode != "main" or page.region in APPARATUS:
            continue
        for num in page.footnotes:
            if not isinstance(num, NoteNo):
                where.append((pos, int(num)))
    order = NoteOrder(reads=len(where))
    if not where:
        return order
    reads = [num for _pos, num in where]
    on_page: dict[int, set[int]] = {}
    for pos, num in where:
        on_page.setdefault(pos, set()).add(num)
    taken = [on_page.get(pos - 1, set()) | on_page[pos] | on_page.get(pos + 1, set())
             for pos, _num in where]
    first = _align(reads, set(), taken)
    pairs = Counter(_pair(r, v) for r, (v, _s) in zip(reads, first)
                    if v is not None and v != r)
    total = sum(pairs.values())
    habits = {p for p, n in pairs.items()
              if p and n >= HABIT_MIN and n >= HABIT_SHARE * total}
    result = _align(reads, habits, taken) if habits else first
    values = [v for v, _r in result]
    outside = sum(v is None for v in values)
    order.irregular = outside > MAX_OUTSIDE * len(values)
    for i, ((pos, read), (value, restart)) in enumerate(zip(where, result)):
        if restart:
            order.restarts.append(pos)
        if value is None:
            order.dropped.append((pos, read))
        elif value != read and not order.irregular and _dense(reads, values, result, i):
            order.changes.setdefault(pos, {})[read] = value
            for a, b in zip(str(read), str(value)):
                if a != b and len(str(read)) == len(str(value)):
                    order.habits[(a, b)] += 1
    return order


def _markers(reads: list[int], notes: list[int]) -> list[int]:
    """The page's markers, in reading order, aligned with its notes: each
    keeps its number where a note has it, takes the note it is one digit away
    from, or stays as read. The markers rise like the notes.

    The text layer misreads each place on its own: on one page the "78" under
    the text is note 73 and the "78" in it note 76. So the markers are read
    against the notes, not renamed with them."""
    # state: index of the last note taken (-1 none) -> (cost, choices)
    states: dict[int, tuple[float, list[int]]] = {-1: (0.0, [])}
    for read in reads:
        nxt: dict[int, tuple[float, list[int]]] = {}
        for last, (cost, chosen) in states.items():
            options = [(last, DROP, read)]
            for j in range(last + 1, len(notes)):
                if notes[j] == read:
                    options.append((j, 0.0, read))
                elif _pair(read, notes[j]):
                    options.append((j, CHANGE, notes[j]))
            for j, price, value in options:
                if j not in nxt or cost + price < nxt[j][0]:
                    nxt[j] = (cost + price, chosen + [value])
        states = nxt
    return min(states.values(), key=lambda s: s[0])[1]


def apply(pages: list, order: NoteOrder) -> None:
    """Renumber the definitions the alignment changed, and read the markers
    on the same page against them."""
    for pos, changes in order.changes.items():
        page = pages[pos]
        page.footnotes = {changes.get(num, num) if not isinstance(num, NoteNo) else num: text
                          for num, text in page.footnotes.items()}
        notes = [int(n) for n in page.footnotes if not isinstance(n, NoteNo)]
        body = "\n".join(page.body_lines)
        found = list(_MARKER_RE.finditer(body))
        values = iter(_markers([int(m.group(1)) for m in found], notes))
        body = _MARKER_RE.sub(lambda m: f"[{next(values)}]", body)
        lines = body.split("\n")
        present = {int(m.group(1)) for m in _MARKER_RE.finditer(body)}
        missing = {v: page.footnotes[v] for v in changes.values() if v not in present}
        if missing:
            lines = substitute_markers(lines, missing, loose=False)
        page.body_lines = lines


def describe(pages: list, order: NoteOrder) -> list[str]:
    """The run-log lines: how the volume counts, and what was read against it."""
    def label(pos):
        page = pages[pos]
        return f"p. {page.label}" if page.label else f"page {page.index}"

    if not order.reads:
        return []
    note_pages = sum(1 for p in pages if p.footnotes)
    starts = [pos for pos in order.restarts]
    if note_pages and len(starts) + 1 >= 0.8 * note_pages:
        how = "anew on every page"
    elif not starts:
        how = "through the volume"
    else:
        shown = ", ".join(label(p) for p in starts[:8]) + (" ..." if len(starts) > 8 else "")
        how = f"in {len(starts) + 1} runs, starting again at {shown}"
    lines = [f"Note order: {order.reads} notes counted {how}"]
    changed = sum(len(c) for c in order.changes.values())
    if changed:
        common = ", ".join(f"{a}->{b} {n}x" for (a, b), n in order.habits.most_common(3))
        lines.append(f"Note numbers read against the count: {changed} changed "
                     f"on {len(order.changes)} pages ({common})")
    if order.dropped:
        lines.append(f"Note numbers outside the count, left as read: {len(order.dropped)}")
    if order.irregular:
        lines.append("Note numbers too irregular to read against a count: none changed")
    return lines


def details(pages: list, order: NoteOrder) -> str:
    """Every change, in page order, for the sidecar."""
    out = ["# Note numbers read against the count (reflow/noteorder.py)", ""]
    for pos in sorted(order.changes):
        page = pages[pos]
        where = f"p. {page.label}" if page.label else f"page {page.index}"
        out.append(f"{where}: " + ", ".join(
            f"{r} -> {v}" for r, v in order.changes[pos].items()))
    if order.dropped:
        out += ["", "# Left out of the count, as read"]
        out += [f"{pages[pos].label or pages[pos].index}: {num}" for pos, num in order.dropped]
    return "\n".join(out) + "\n"
