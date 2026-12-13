"""
PDF text reflow for scanned books.

Input: a directory of OCR text files (one per page, sorted).
Output: a merged TXT file with:
  - reconstructed paragraphs
  - de-hyphenated words
  - footnotes indented at the end of the paragraph
  - page markers [p. NN] inline
  - footnote markers [NN] in the running text
"""

from __future__ import annotations
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from scriptor._text import plural, space_note_refs
from scriptor.page import RAISED
from scriptor.reflow.footnotes import (
    ASTERISK_MARKER,
    CONTINUES,
    FOOTNOTE_BARE_RE,
    FOOTNOTE_RE,
    PLACED_MARKER_RE,
    SUPERSCRIPT_DIGITS,
    NoteNo,
    _shape_kind,
    added_after,
    continues,
    definition_numbers,
    definition_start,
    leaves_bracket_open,
    note_no,
    note_starts,
    placed_number,
    split_small_type_block,
    substitute_markers,
    witnessed_block_start,
)
from scriptor.reflow.pagelabel import PAGE_MARKER_RE, decode_label, detect_page_label

# --- Configuration ---
INDENT = "    "                # indent of footnotes at the end of the paragraph
# FOOTNOTE_RE, PLACED_MARKER_RE, SUPERSCRIPT_DIGITS, substitute_markers and the
# marker rules (glued_marker, ASTERISK_MARKER) live in footnotes.py; page-label
# detection lives in pagelabel.py (both above).


# A footnote's identity inside a paragraph: (which page it came from, number
# printed next to it there). The printed number alone will not do — numbering
# restarts on every page in many books, while a paragraph may span the break, so
# two different notes would both be "1". Keying on that number silently drops one
# of them (KONZEPT_scriptor_v2.md §5.8: do not hard-wire "page-local").
FnKey = tuple[int, int]


@dataclass(frozen=True)
class FolioCandidate:
    """A line that *might* be the page's printed folio, and where it stood.

    The detector used to delete the line it read as a label before anything had
    checked whether it was one, so a chapter number or a footnote number at the
    edge of a page vanished from the book without trace. Now the decision
    belongs to the source consensus, and a candidate it does not confirm is put
    back by ``restore_rejected_folios``.

    The line is still lifted out of the page rather than left standing: on the
    TXT path the footnote block is found by convention, and a folio sitting at
    the foot of the page would be read as the tail of the last note.
    """

    line_index: int     # where it belongs in body_lines
    text: str           # the whole line, as it stood
    label: str          # what detect_page_label read out of it
    edge: str           # "top" | "bottom"


@dataclass
class Page:
    num: int                              # ordinal value of the label (-1 = none)
    body_lines: list[str]                 # raw body lines
    footnotes: dict[int, str] = field(default_factory=dict)  # number -> text
    # The shapes the page's accepted notes open with at the foot, by
    # footnotes._shape_kind ("1)", "1.", "1"): what notestyle.classify_form
    # reads the volume's form from.
    note_forms: Counter = field(default_factory=Counter)
    mode: str = "main"                    # frontmatter | toc | main | entries-* | raw
    # The region this page belongs to (PREPARED_FORMAT_SPEC §4.4), set by
    # reflow/regions.py. ``mode`` says how the page is set, ``region`` says
    # what it is — a bibliography a publisher indents like prose is still a
    # bibliography. None until assign_regions has run.
    region: str | None = None
    label: str | None = None              # the page's label, verbatim ("xiv", "312")
    # Where ``label`` comes from — the strongest witness that confirmed it here:
    #
    #   "printed"    read off the page itself
    #   "catalogue"  the PDF's own PageLabels
    #   "toc"        the volume's table of contents names this page in print
    #   "computed"   derived from the pagination sequence, nobody observed it
    #
    # The distinction is not bookkeeping: a computed label is an inference, and
    # a rule that draws structural conclusions from a label must not draw them
    # from an inference — assign_modes reads the printed "1" as the start of the
    # body, and the title page of a volume counted from 1 would otherwise claim
    # it. For the same reason "toc" is its own value rather than being folded
    # into "catalogue": Masones carries no PDF catalogue at all and six of its
    # pages are named by its contents, and a consumer weighing a citation has to
    # be able to tell those apart. Contract with archilles — a new value here is
    # to be carried over there.
    label_source: str | None = None
    index: int = -1                       # physical page, 1-based file ordinal
    label_top: str | None = None          # label candidate at top of the page
    label_bottom: str | None = None       # label candidate at bottom of the page
    # The label the document's own catalogue states (PDF PageLabels), measured
    # by the backend. reconcile_page_numbers believes it only where it agrees
    # with the labels actually detected on the printed pages.
    backend_label: str | None = None
    # A chapter title the outline states for this page and the page confirmed
    # (reflow/outline.py). Rendered as a heading before the page's text.
    heading: str | None = None
    # Where that heading stands. The placement (reflow/placement.py) marks the
    # heading on the line it found it on and names it here as well, because
    # assign_modes, assign_regions and the contents search read this field and
    # know nothing of marks. It is then not rendered a second time.
    heading_in_body: bool = False
    # Small-type lines above the first definition of this page's footnote
    # block: the tail of a note that began on the previous page. Consumed by
    # attach_continuations, None afterwards.
    fn_continuation: str | None = None
    # Lines lifted out as possible folios, still awaiting the verdict.
    folio_candidates: list[FolioCandidate] = field(default_factory=list)
    # How much the source consensus trusts this page's label, 0..1. None where
    # no verdict has run.
    label_confidence: float | None = None
    # Endnotes this page's markers claim (reflow/endnotes.py): number -> (the
    # head of their collection, label and physical position of the page they
    # are printed on). Their texts stand in ``footnotes`` like any note's.
    endnotes: dict[int, tuple[str | None, str | None, int]] = field(default_factory=dict)
    # A page of the notes part whose notes have left for the definitions. It
    # keeps its page marker even where nothing else of it stays.
    notes_part: bool = False

    def __post_init__(self) -> None:
        # ``num`` is the ordinal, ``label`` the identity. For an arabic page the
        # two coincide, so callers that only know a number (tests, older code)
        # still get a usable label. reconcile_page_numbers sets both explicitly.
        if self.label is None and self.num >= 0:
            self.label = str(self.num)
        if self.label is not None and self.label_source is None:
            self.label_source = "printed"


# ----------------------------------------------------------------------
# 1) Parse page: split body / footnotes / page number
# ----------------------------------------------------------------------

def parse_page(
    text: str,
    fn_block: list[str] | None = None,
    *,
    geometry_verified: bool = False,
    deferred_top: int = 0,
    last_note: int | None = None,
    last_read: int | None = None,
) -> Page | None:
    """Parse a single page file. Returns None if empty.

    ``last_note`` is the highest note the pages before this one opened; a
    four-digit number opens the page's first note only where it continues
    that numbering (``footnotes.continues``). Within the block every further
    note has to follow the one before it or start the count again
    (``footnotes.follows``); otherwise it is the next line of that note,
    opening with a number that is no note -- a page, a day, a year.
    ``last_read`` is the last note of the last page that had notes: on bare
    text a "NN Text" line continuing it opens the block
    (``footnotes.witnessed_block_start``).

    ``fn_block`` carries the page's footnote block where the geometry already
    verified it (small type at the bottom, see ``split_small_type_block``).
    Inside such a block the ``NN.`` convention is trusted alongside ``NN)``;
    on bare text it never is.

    ``deferred_top`` is how many leading lines the strippers left standing for
    the placement to judge (``reflow.heads``). They are furniture in waiting,
    and the page's own folio stands below them: a volume that prints its
    number on a line of its own under the running head had that number read
    until the head stopped being deleted here, and would otherwise lose the
    printed reading for the pages concerned -- 49 of Militarizing Men's 276.

    ``geometry_verified`` says the page was reassembled from measured lines.
    Then ``split_small_type_block`` has already looked for a footnote block and
    an empty ``fn_block`` is an answer, not a gap: the page carries no small
    type, so there is no block, and the bare ``NN)`` convention must not
    overrule that — a numbered list ("1) …") would otherwise swallow the page
    from its first item on. Without geometry (the TXT path) the convention is
    all we have and is trusted as before.
    """
    text = text.translate(SUPERSCRIPT_DIGITS)
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines and not fn_block:
        return None

    # Collect page-label candidates at the first AND last non-empty line. Which
    # edge the volume paginates at, and whether either candidate is a folio at
    # all, is settled later by the source consensus. Each candidate is kept with
    # the place it held, so one the consensus rejects can be put back
    # (``restore_rejected_folios``) instead of being lost on a guess.
    candidates: list[FolioCandidate] = []
    label_top = None
    label_bottom = None
    if lines:
        lb = detect_page_label(lines[-1])
        if lb is not None:
            label_bottom = lb
            candidates.append(
                FolioCandidate(len(lines) - 1, lines[-1], lb, "bottom"))
            lines.pop()
    if len(lines) > deferred_top:
        lt = detect_page_label(lines[deferred_top])
        if lt is not None:
            label_top = lt
            candidates.append(
                FolioCandidate(deferred_top, lines[deferred_top], lt, "top"))
            lines.pop(deferred_top)
            # The bottom candidate moves up by one, and so does its home.
            candidates = [
                FolioCandidate(c.line_index - 1, c.text, c.label, c.edge)
                if c.edge == "bottom" else c
                for c in candidates
            ]
    page_num = -1  # provisional; the source consensus sets num and label

    # Footnote block: starting at the first line that begins with "NN)".
    # Only consulted where the geometry could not answer the question itself —
    # and a cut block answers it just as much as an empty one does. Running the
    # convention over a body the geometry already separated would let a
    # numbered list ("1) …") swallow the page from its first item on, which is
    # exactly the defect the empty case was fixed for.
    fn_start = None
    shape = FOOTNOTE_RE.match
    if not geometry_verified:
        for i, ln in enumerate(lines):
            m = FOOTNOTE_RE.match(ln)
            num = note_no(m.group(1)) if m else None
            # "28)" under "(Röm. 11," closes the parenthesis the line above
            # opened; read as note 28 it took the rest of the page into the
            # apparatus (Taubes pp. 87, 345).
            if (m and (continues(num, last_note) or added_after(num, last_read))
                    and not (i and leaves_bracket_open(lines[i - 1]))):
                fn_start = i
                break
        if fn_start is None:
            # "NN Text", where the count or a marker above vouches for NN.
            fn_start = witnessed_block_start(lines, last_read)
            if fn_start is not None:
                shape = FOOTNOTE_BARE_RE.match

    body_lines: list[str] = []
    fn_lines: list[str] = []
    if fn_start is None:
        body_lines = lines
    else:
        body_lines = lines[:fn_start]
        fn_lines = lines[fn_start:]

    # Assemble footnotes (join multi-line notes, dehyphenate). The lines between
    # the block start and the block's first note are no note: the start was a
    # number the count did not take ("1) Wahl und Krönung …", an enumeration
    # inside the note continued from the page before). They go back behind the
    # text they were cut from -- dropped, Kern's p. 141 lost seventeen lines.
    forms: Counter = Counter()
    footnotes, stray = _assemble_footnotes(fn_lines, shape, last_note, last_read, forms)
    body_lines = body_lines + stray

    # The size-verified block from the page geometry. Lines above its first
    # definition are the tail of a note that began on the previous page.
    fn_continuation: str | None = None
    asterisk_note = False
    if fn_block:
        block = [ln.translate(SUPERSCRIPT_DIGITS).rstrip() for ln in fn_block]
        block_notes, leading = _assemble_footnotes(block, definition_start, last_note,
                                                   last_read, forms)
        footnotes.update(block_notes)

        # An asterisk note: a line of the leading run opens with "*", and the
        # page's text carries the asterisk glued to a word -- the title of an
        # article, where the journal says where it first appeared. It is a
        # note of its own, number 0, not the tail of the note before: on
        # Patzold's first page there is no note before it, and as a
        # continuation that could not be attached the whole of it was lost.
        # Without the asterisk in the text the run stays a continuation.
        # The asterisk itself stays where it is: it mostly stands in a title,
        # and a heading resolves no marker -- "[0]" was left there as text. The
        # note is anchored the way every note is whose marker went unplaced.
        star = next((k for k, ln in enumerate(leading) if ln.lstrip().startswith("*")),
                    None)
        if (star is not None and 0 not in footnotes
                and any(ASTERISK_MARKER.search(ln) for ln in body_lines)):
            footnotes[0] = dehyphenate_join(leading[star:]).lstrip("* ").strip()
            leading = leading[:star]
            asterisk_note = True
        if leading and last_note is None and asterisk_note:
            # Above the asterisk note, before any note of the volume: nothing
            # this could continue. Small type the page set, not apparatus
            # ("© Ш. Патцольд; Г. И. Борисов (перевод), 2017") -- back to the
            # text rather than lost with an unattachable continuation.
            body_lines = body_lines + leading
            leading = []
        if leading:
            fn_continuation = dehyphenate_join(leading).strip() or None

    # Replace footnote markers in the body with [NN] (in-place on body_lines)
    # On bare text only a marker glued to its word is trusted (see there).
    body_lines = substitute_markers(body_lines,
                                    {k: v for k, v in footnotes.items()
                                     if not (asterisk_note and k == 0)},
                                    loose=geometry_verified or bool(fn_block))

    return Page(
        num=page_num,
        body_lines=body_lines,
        footnotes=footnotes,
        note_forms=forms,
        label_top=label_top,
        label_bottom=label_bottom,
        fn_continuation=fn_continuation,
        folio_candidates=candidates,
    )


def _assemble_footnotes(
    fn_lines: list[str], matcher, last: int | None = None,
    last_read: int | None = None, forms: Counter | None = None,
) -> tuple[dict[int, str], list[str]]:
    """Join multi-line definitions, dehyphenated. Returns (notes, leading) —
    ``leading`` being the lines before the first definition start.

    Which lines open a note is the block's longest run of numbers that
    follow one another (``footnotes.note_starts``, ``last`` being the
    volume's highest note so far). Any other line that opens with a number
    is the next line of the note before: "S. 390," / "393 Rn. 10 ff.",
    "(Paris," / "1958); J. H. W."

    Numbers the OCR read as a column of their own ("3" / "4" / "Franz
    Overbeck, …" / "Eberhard Vischer, …") stand on empty notes, and the text
    after them belongs to all of them. It is dealt out where the numbers count
    up one by one and the text falls into exactly as many notes as there are
    numbers, each ending a sentence; any other count says nothing, and the
    text stays with the last number and the others stay empty, as before. An
    empty note is kept: a continuation from the next page joins the last
    note of the page, and dropping "33)" handed La masonería's continuation
    to note 27."""
    footnotes: dict[int, str] = {}
    leading: list[str] = []
    entries: list[tuple[int, list[str]]] = []
    starts = dict(note_starts(fn_lines, last, matcher, last_read))
    if forms is not None:
        forms.update(_shape_kind(fn_lines[i].replace(CONTINUES, "")) for i in starts)

    for i, ln in enumerate(fn_lines):
        # A line the block's geometry said continues a note (CONTINUES) was
        # kept from opening one; it reads on with its number.
        ln = ln.replace(CONTINUES, "")
        if i in starts:
            entries.append((starts[i], [matcher(ln).group(2)]))
        elif not entries:
            leading.append(ln)
        else:
            entries[-1][1].append(ln)

    stacked: list[int] = []
    for num, buf in entries:
        footnotes[num] = dehyphenate_join(buf).strip()
        if not footnotes[num]:
            stacked.append(num)
            continue
        if stacked:
            parts = _sentences([part for part in buf if part.strip()])
            if (len(parts) == len(stacked) + 1
                    and stacked + [num] == list(range(stacked[0], num + 1))):
                for n, part in zip(stacked, parts):
                    footnotes[n] = dehyphenate_join(part).strip()
                footnotes[num] = dehyphenate_join(parts[-1]).strip()
            stacked = []
    return footnotes, leading


# A dash between blanks at the head of a page's first line: it goes with the
# words before it, in front of the page marker.
_LEAD_DASH = re.compile(r"([–—])(?:\s+|$)")
# A line of nothing but marks between two sections (spec §4.10), and the form
# each set of marks is declared as.
_SECTION_LINE = re.compile(r"^\s*(?:(?:[*✱✳∗][\s.]*){3,}|⁂|(?:[~∼][\s]*){3,}|(?:[·•][\s]*){3,})\s*$")


def _section_form(line: str) -> str:
    s = line.strip()
    return ("asterism" if s == "⁂" else "tildes" if s[0] in "~∼"
            else "dots" if s[0] in "·•" else "asterisks")


_NOTE_ENDS = re.compile(r"[.!?][\"'“”»«)\]]*$")


def _sentences(lines: list[str]) -> list[list[str]]:
    """Lines grouped into notes: a group ends on a line closing a sentence,
    and the next opens on a capital or a quotation mark."""
    groups: list[list[str]] = [[]]
    for i, ln in enumerate(lines):
        groups[-1].append(ln)
        nxt = lines[i + 1].lstrip() if i + 1 < len(lines) else ""
        if nxt and _NOTE_ENDS.search(ln.rstrip()) and (nxt[0].isupper() or nxt[0] in "\"'„“»«"):
            groups.append([])
    return groups


def notes_sidecar(records: list, pages: list[Page]) -> dict:
    """The notes sidecar (PREPARED_FORMAT_SPEC §6.6): one record per footnote,
    in the order of its document-wide id, so that a consumer can name the note
    behind ``[^N]`` the way the volume prints it.

    A page is given as the volume prints it -- label, and the occurrence of
    that label counted from the start, where a volume prints one twice -- and
    by its physical position. An endnote carries the head of its collection
    and the page its text is printed on as well. An added note ("12f",
    ``NoteNo``) carries its printed number beside the one it counts as: the
    letter is how the volume and every work citing it address the note.
    """
    occurrence: dict[int, int] = {}
    seen: Counter[str] = Counter()
    for p in pages:
        if p.label is not None:
            seen[p.label] += 1
            occurrence[p.index] = seen[p.label]

    def where(label: str | None, index: int) -> dict:
        return {"label": label, "occurrence": occurrence.get(index), "position": index}

    out = []
    for nid, page, number, synthetic in records:
        rec = {"id": nid, "number": int(number), "anchor": where(page.label, page.index),
               "synthetic": synthetic}
        if isinstance(number, NoteNo):
            rec["printed"] = str(number)
        if number in page.endnotes:
            title, label, index = page.endnotes[number]
            rec["collection"] = title
            rec["printed_on"] = where(label, index)
        out.append(rec)
    return {"version": 1, "notes": out}


def _without_folio(lines: list[str], page: Page) -> list[str]:
    """A page's lines without the folio the consensus confirmed at either
    edge. Only the confirmed one: Meisel p. 402 opens "20 TE, S. 136, 134,
    135.", which reads as folio and head until the consensus rejects it -- and
    is note 20 of the fourth chapter."""
    from scriptor.reflow.pagelabel import strip_ornament

    lines = list(lines)
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    if page.label is None:
        return lines
    # A bare number equal to the label is the folio whoever named the page:
    # Van der Toorn's labels come from the PDF catalogue, and its folios stood
    # in the notes as the last words of the collection heads above them.
    confirmed = {c.text.strip() for c in page.folio_candidates
                 if c.label == page.label and page.label_source == "printed"}
    for edge in (-1, 0):
        if lines and (lines[edge].strip() in confirmed
                      or strip_ornament(lines[edge]) == page.label.strip()):
            lines.pop(edge)
    return lines


def attach_continuations(pages: list[Page]) -> int:
    """Reattach a definition that ran over the page break to its note.

    The continuation extends the highest-numbered note of the nearest earlier
    page that has any — footnotes print in reading order, so the note broken
    by the page edge is the last one begun. Returns how many were reattached;
    an unattachable continuation stays on its page for the audit to see.
    """
    attached = 0
    for i, page in enumerate(pages):
        if not page.fn_continuation:
            continue
        for prev in reversed(pages[:i]):
            if prev.footnotes:
                num = max(prev.footnotes)
                prev.footnotes[num] = dehyphenate_join(
                    [prev.footnotes[num], page.fn_continuation]
                )
                page.fn_continuation = None
                attached += 1
                break
    return attached


def reconcile_page_numbers(pages: list[Page], chapters=(), edges=None) -> str:
    """Set every page's label from the source consensus; say what won.

    Kept under its old name because the call site and the tests speak it. The
    work now happens in ``reflow/pagination``: witnesses state what each page is
    called, and the plan that explains the most of them decides
    (docs/internal/2026-08-13-quellen-verbund-design.md).

    ``chapters`` are confirmed chapter openings; they contribute boundary
    candidates, never a label. ``edges`` are the measured outermost lines per
    physical page, which buy the second reading (see ``run_verdict``).
    """
    from scriptor.reflow.pagination.verdict import run_verdict

    return run_verdict(pages, chapters=chapters, edges=edges).description


def cut_confirmed_folios(pages: list[Page], edge: str) -> int:
    """Take the folio out of the body where the consensus confirmed it there.

    ``parse_page`` lifts out what the narrow reading recognises. What the second
    round reads it never saw, so those lines are still standing in the text --
    and a page number inside running prose is not a duplicate, it is damage: La
    masonería joined "… años de an" to "helos compartidos" across a page break
    and produced "anXI helos", a word torn in half by its own folio.

    Only a line that is *nothing but* the label goes, ornament included, and
    only at the edge this volume paginates at. A line saying more than the
    number is a running head the generic stripper left standing, and deleting it
    would cost a word of the book to save a number.
    """
    from scriptor.reflow.pagelabel import strip_ornament

    cut = 0
    for p in pages:
        if p.label is None or p.label_source != "printed":
            continue
        indices = [i for i, ln in enumerate(p.body_lines) if ln.strip()]
        if not indices:
            continue
        i = indices[-1] if edge == "bottom" else indices[0]
        if strip_ornament(p.body_lines[i]) == p.label.strip():
            del p.body_lines[i]
            cut += 1
    return cut


def restore_rejected_folios(pages: list[Page]) -> int:
    """Put back the candidate lines the consensus did not confirm. Returns how
    many.

    A line lifted out as a possible folio and then rejected is a line of the
    book -- a chapter number, a footnote number, a year on the imprint page.
    What it is instead is a question for the audit; that it stays in the text is
    not.

    Restored at the place it held, clamped to the body's length: where the page
    also carried an apparatus, the body is shorter than the page was, and a
    rejected bottom candidate lands at the end of the prose rather than below
    the notes. The line survives; its exact seat is a judgement nobody can make
    from a rejected reading.
    """
    restored = 0
    for p in pages:
        for c in sorted(p.folio_candidates, key=lambda c: c.line_index,
                        reverse=True):
            confirmed = (p.label is not None
                         and p.label_source == "printed"
                         and c.label == p.label)
            if confirmed:
                continue
            p.body_lines.insert(min(c.line_index, len(p.body_lines)), c.text)
            restored += 1
    return restored


# ----------------------------------------------------------------------
# 2) Helper functions: de-hyphenation
# ----------------------------------------------------------------------

# Short German connecting words before which a hyphen is kept (a compound
# with an elided base word, e.g. 'Einzel- und Gesamt…').
#
# German, and it has to stay German while the language of a passage is
# unknown — this is the counter-example to the catalogue in
# ``scriptor.languages``, where every language applies at once. That is safe
# for the heading vocabulary, which is asked at six lines per page and must
# match a whole short line. This rule is asked at every line of the volume,
# and at that reach a second language does not add recognition, it destroys
# it.
#
# Measured over the corpus: adding the Dutch `en` fires eight times in Bauer's
# 3100 hyphenated line pairs, and every one of them is a German inflectional
# ending torn in half — "Re-Fotografi- en", "Muse- en", "neu- en",
# "Kriteri- en" — against ten genuine hits of the German rule. The commonest
# German word ending is the Dutch connecting word.
#
# Nor is there anything to gain by it: the elided compound is a German habit.
# The Italian rule fires once in 3831 hyphen pairs, the French none in 1045.
# Internationalising this is possible only once the language of the passage
# is known. See docs/internal/2026-08-13-sprachstruktur-design.md §5.1.
KEEP_HYPHEN_BEFORE = re.compile(
    r"^(und|oder|bis|sowie|wie|als|zur?|zum?|noch|aber)\b", re.IGNORECASE
)


def is_hard_hyphen(prev: str, next_line: str) -> bool:
    """True if the '-' at the end of prev is a genuine compound hyphen (should
    be kept), False for a line-break hyphen (should disappear)."""
    return bool(KEEP_HYPHEN_BEFORE.match(next_line.lstrip()))


def dehyphenate_join(lines: list[str]) -> str:
    """Join lines; resolves 'word-\\n' into 'word'."""
    out = []
    for i, ln in enumerate(lines):
        if i == 0:
            out.append(ln)
            continue
        prev = out[-1]
        if (
            prev.endswith("-")
            and len(prev) >= 2
            and prev[-2].isalpha()
            and ln[:1].isalpha()
            and not is_hard_hyphen(prev, ln)
        ):
            out[-1] = prev[:-1] + ln.lstrip()
        else:
            out[-1] = prev + " " + ln.lstrip()
    return out[0] if out else ""


# ----------------------------------------------------------------------
# 3) Calibration: determine the line-length threshold for paragraph ends
# ----------------------------------------------------------------------

# Sane fallback threshold when the main-page histogram is empty/degenerate —
# better to under-break paragraphs than to return 0 (which breaks at every line).
CALIB_FALLBACK_MIN = 40

# ----------------------------------------------------------------------
# Region/mode detection
# ----------------------------------------------------------------------

# How a list region is set, read off the heading that opens it
# (``assign_treatment``). A bibliography headed "N. Literatur" is set as
# entries, capitalised surnames at the start of a line being clear markers; an
# index or a list of abbreviations under its numbered German heading line by
# line, its OCR column scan being too often broken to reflow. Only these forms,
# and only inside the region they open.
#
# They were triggers of ``assign_modes`` once, firing on a page and persisting
# until the next one whatever the regions said. Klinghardt binds both parts of
# *Das älteste Evangelium* into one PDF, and the introduction to part II has a
# section "3. Literatur" on the reconstructions it draws on. From that line on
# all of part II -- 831 pages -- was set as list entries, whose renderer emits
# no footnotes: 211 of 941 notes went that way. The regions never read that
# section as a bibliography, so bound to the region the treatment does not
# start there at all, and wherever it does start it ends where the region
# does -- by construction rather than by a repair afterwards.
#
# "N. Quellen" was among the triggers and is not here: the region vocabulary
# names no bare "Quellen", and no volume of the test stock prints the form.
TREATMENT_TRIGGERS: dict[str, tuple[re.Pattern[str], str]] = {
    "bibliography": (re.compile(r"^\d+\.\s+Literatur\s*$"), "entries-versal"),
    "index": (re.compile(
        r"^\d+\.\s+(?:Personenregister|Sachregister|Ortsregister)\s*$"), "raw"),
    "abbreviations": (re.compile(r"^\d+\.\s+Abkürzungsverzeichnis\s*$"), "raw"),
}


def _opening_lines(p: Page) -> list[str]:
    """What a page opens with: the heading the outline cut off its body, then
    its first ten lines with text. A confirmed heading must still be seen —
    "Contents" cut away would let the contents page reflow as prose."""
    return ([p.heading.strip()] if p.heading else []) + [
        ln.strip() for ln in p.body_lines if ln.strip()
    ][:10]


# Prose classifier: a page counts as running text if at least PROSE_MIN_LINES
# non-empty body lines exist and a sufficient fraction of them lies near the
# dominant body width (± PROSE_BAND).
PROSE_MIN_LINES = 5
PROSE_BAND = 0.30          # ±30% of the dominant width counts as a "full line"
PROSE_FRACTION = 0.5       # this fraction of full lines makes a page prose

# How far into a volume its front matter may reach. Same bound, and for the
# same reason, as ``regions.front_matter_zone_end``: nine of sixteen measured
# volumes print their contents at the *end*, so any rule that reads a list as
# front matter needs a bound, or one at 98 % declares the whole book front
# matter.
FRONT_MATTER_FRACTION = 0.1


def estimate_body_width(pages: list[Page]) -> int:
    """Dominant body line width across all pages (most common length)."""
    lengths: Counter[int] = Counter()
    for p in pages:
        for ln in p.body_lines:
            if ln.strip():
                lengths[len(ln.rstrip())] += 1
    if not lengths:
        return 0
    return lengths.most_common(1)[0][0]


def is_prose_page(
    page: Page,
    width: int,
    *,
    min_lines: int = PROSE_MIN_LINES,
    band: float = PROSE_BAND,
) -> bool:
    """True if the page consists mostly of lines near ``width``."""
    if width <= 0:
        return False
    body = [len(ln.rstrip()) for ln in page.body_lines if ln.strip()]
    if len(body) < min_lines:
        return False
    lo = width * (1 - band)
    full = sum(1 for n in body if n >= lo)
    return full / len(body) >= PROSE_FRACTION


# What an imprint page prints: the rights, the printer, the catalogue record.
# The strong signs name a book's imprint and seldom anything else; the weak
# ones stand on an article's first page as well ("© 2019 by the authors").
_IMPRINT_STRONG = re.compile(
    r"\bISBN\b|Library of Congress|Cataloging-in-Publication|Cataloguing|"
    r"Nationalbibliothek|Deutschen Bibliothek|CIP-Titelaufnahme|CIP-Einheitsaufnahme|"
    r"Printed in\b|Gedruckt in\b|Imprimé en\b|Stampato in\b|Impreso en\b|"
    r"all rights reserved|Alle Rechte vorbehalten|tous droits|tutti i diritti|"
    r"derechos reservados", re.I)
_IMPRINT_WEAK = re.compile(r"©|\bCopyright\b", re.I)


def imprint_page(pages: list[Page], width: int, limit: int) -> int | None:
    """Where the imprint stands among the first ``limit`` pages, if it does.

    A page is the imprint when it carries two signs of one, one of them
    strong, and does not read as running text; or three strong signs, since
    a German imprint sets its catalogue record as a paragraph. A first page
    of an article, with its copyright line beside the abstract, is running
    text and has one strong sign at most ("All rights reserved")."""
    for position, p in enumerate(pages[:limit]):
        text = " ".join(p.body_lines)
        strong = {m.group(0).lower() for m in _IMPRINT_STRONG.finditer(text)}
        weak = {m.group(0).lower() for m in _IMPRINT_WEAK.finditer(text)}
        if len(strong) >= 3 or (strong and len(strong) + len(weak) >= 2
                                and not is_prose_page(p, width)):
            return position
    return None


def assign_modes(pages: list[Page]) -> None:
    """Sets p.mode for every page to frontmatter, toc or main.

    Starting mode is 'frontmatter'. A contents heading switches to toc. The
    frontmatter->main transition is hybrid: it fires on the first page that
    either looks like running text (is_prose_page) OR carries book page 1 —
    this correctly detects volumes without an arabic-1 trigger (Snell),
    without losing the previous behaviour (safe fallback).

    The list treatments (entries, raw) are not decided here but behind the
    regions, by ``assign_treatment``. The words of the contents heading are
    the region module's: they lived here once as a second vocabulary beside
    ``regions._VOCABULARY["contents"]``, only the other one was maintained,
    and this list never learned Dutch, Russian or Portuguese — De eerste
    minister's "Inhoud", a title its own outline confirms, matched nothing,
    and the volume lost its contents entirely.

    Up to the imprint (``imprint_page``) nothing ends the front matter: a
    series page listing the series' titles reads as running text, and read
    so it ended the front matter before the title page and the imprint,
    which were then set as paragraphs, their lines glued together (Ando:
    "University of California Press Berkeley and Los Angeles, California
    University of California Press, Ltd.").
    """
    from scriptor.reflow.cover import distributor_cover
    from scriptor.reflow.regions import region_of_heading
    from scriptor.reflow.toc import is_toc_page
    width = estimate_body_width(pages)
    front_limit = max(1, int(len(pages) * FRONT_MATTER_FRACTION))
    imprint = imprint_page(pages, width, front_limit)
    mode = "frontmatter"
    for position, p in enumerate(pages):
        # A distributor's cover sheet is set as running text, and read as such
        # it ended the front matter on the first page (reflow/cover).
        if position == 0 and (who := distributor_cover(p.body_lines)):
            print(f"Page 1 is {who}'s cover sheet: front matter", file=sys.stderr)
            p.mode = "frontmatter"
            continue
        if any(region_of_heading(line) == "contents" for line in _opening_lines(p)):
            mode = "toc"
        # Read structurally — nearly every line ending in a page number — and
        # asked by position, not by the mode we happen to be in. The mode was
        # the wrong gate: an imprint page whose picture credits are set as
        # running text ends the front matter before the contents is reached,
        # and the contents behind it was then never examined at all (De
        # eerste minister). The bound is what keeps this safe, because an
        # index reads the same way and is told apart by nothing but where it
        # stands.
        elif is_toc_page(p) and (mode == "frontmatter" or position < front_limit):
            mode = "toc"
        # The printed "1" says the body starts here. A computed one says only
        # that the volume counts its title page, which every volume counted
        # from 1 does — reading it as the body would hand the whole front
        # matter to the main text.
        elif mode in ("frontmatter", "toc") and (imprint is None or position > imprint) and (
            is_prose_page(p, width)
            or (p.label == "1" and p.label_source == "printed")
        ):
            mode = "main"
        p.mode = mode


def assign_treatment(pages: list[Page]) -> Counter[str]:
    """Set the list treatment on each run of a region that calls for one; the
    number of pages set, by treatment.

    Runs after ``assign_regions``. A run is a stretch of consecutive pages of
    one region; its opening page decides by the form in TREATMENT_TRIGGERS,
    and the treatment covers that run and nothing beyond it. The regions close
    an apparatus on evidence a trigger never consulted — the next region
    heading, a chapter the outline confirms, a run of prose pages — so an
    index behind the bibliography is not set as entries because the
    bibliography was, and part II behind it is running text again.

    Only a page read as running text takes a treatment. Front matter and the
    contents are measured on the page (``assign_modes``) and stay what they
    were measured as.
    """
    treated: Counter[str] = Counter()
    start = 0
    while start < len(pages):
        region = pages[start].region
        end = start + 1
        while end < len(pages) and pages[end].region == region:
            end += 1
        trigger = TREATMENT_TRIGGERS.get(region) if region else None
        if trigger and any(trigger[0].match(line) for line in _opening_lines(pages[start])):
            for p in pages[start:end]:
                if p.mode == "main":
                    p.mode = trigger[1]
                    treated[trigger[1]] += 1
        start = end
    return treated


def front_matter_notes_as_text(pages: list[Page], fn_blocks: list) -> int:
    """Put the small type cut from a page of front matter back under its text.

    Front matter is rendered line by line and its footnotes are not rendered
    at all, so a block cut from it vanished -- and was still counted as a
    footnote. Fried's imprint opens "1. Auflage. 2013" in 8pt: read as note 1,
    it took the imprint out of the master and left the audit one note above
    the definitions, which refused the bundle. On such a page the block is
    text, and it goes back as printed; where no block was cut (the TXT path
    reads notes off the text), the notes go back as the lines they were.
    ``fn_blocks`` are parallel to the physical pages. Returns how many pages.
    """
    moved = 0
    for p in pages:
        if p.mode != "frontmatter" or not p.footnotes:
            continue
        block = fn_blocks[p.index - 1] if 1 <= p.index <= len(fn_blocks) else None
        p.body_lines.extend(block or [f"{n} {t}" for n, t in sorted(p.footnotes.items())])
        p.footnotes = {}
        moved += 1
    return moved


def calibrate_threshold(pages: list[Page], peak_fraction: float = 0.25) -> tuple[int, Counter[int]]:
    """
    Collects the lengths of all body lines, determines the left edge of the
    main peak ('full running-text lines'), and derives from it the maximum
    value at which a line still counts as 'suspiciously short'.

    Procedure:
      1. Find the mode of line lengths (= most common length, typical full width)
      2. Walk left from the mode until count < peak_fraction × peak_count
      3. That position is the left edge; threshold = position − 1.

    Long tails (indexes, headings) and a possible second peak in the
    footnotes do not affect the result.
    """
    lengths: Counter[int] = Counter()
    for p in pages:
        if not p.body_lines or p.mode != "main":
            continue
        # Exclude the last line of each page — almost always short due to layout
        for ln in p.body_lines[:-1]:
            if ln.strip():
                lengths[len(ln)] += 1

    if not lengths:
        return CALIB_FALLBACK_MIN, lengths

    mode_len, mode_count = lengths.most_common(1)[0]
    cutoff = mode_count * peak_fraction
    left_edge = mode_len
    for ln_len in range(mode_len, 0, -1):
        if lengths.get(ln_len, 0) < cutoff:
            left_edge = ln_len + 1
            break
    threshold = left_edge - 1
    return threshold, lengths


# ----------------------------------------------------------------------
# 4) Process body: paragraph reconstruction + insert page markers
# ----------------------------------------------------------------------

# Simple sentence-end detection. Both curly double quotes close sentences:
# German quotations end on “ („…“), English ones on ” (“…”) — Zuckerman.
# A closing quote ends a sentence only behind the full stop it closes over: a
# short line on "known as “New Rome,”" (Gregory, Byzantium) or "si suole
# chiamare «la caduta »" (Mazzarino) is the middle of a sentence, and both
# opened a paragraph there. Where the stop stands outside the quote ("«la
# caduta».") the line ends on the stop itself. A space may stand between the
# stop and its quote: the OCR sets one before a broken pair ('S. 1-14. ""',
# Taubes).
SENT_END = re.compile(r"[.!?](\s*[»«“”\"’'])*$")

# A title, though, ends on the quote itself and on no stop: "IV. The wording
# and meaning of the “Constitutum Constantini”" (Fried, Donation), "“Scribe”
# and “Sage”" (van der Toorn), the cells of a family tree. A paragraph made of
# short lines only still closes on the quote — the sentence a short line breaks
# off has run full lines before it.
_CLOSING_QUOTE = re.compile(r"[»«“”\"’']$")

# Placed footnote markers at the end of a line ("… Occident.” [1]" or even
# "… country. [4] [5]"). They stand *after* the full stop and would hide it
# from SENT_END — the paragraph-end check looks at the line without them, and
# without the RAISED mark that may stand between the stop and the first of
# them ("… S. 327–351.<RAISED> [17]").
_TRAILING_MARKERS = re.compile(rf"{RAISED}?(\s*\[\d{{1,4}}\])+$")

# A note number nobody placed, flattened from its superscript onto the line:
# "as “Belgian Rome.”2", "had disintegrated.4". An endnote volume leaves every
# one of them in the body, and a chapter whose paragraphs all close on a note
# came out as two paragraphs (Gregory, Byzantium). Only directly behind the
# closing punctuation, so that "in 410" stays a number in the sentence, and
# not behind a digit: "für 90.000" and "УДК 321.64" are one number (Bauer).
_TRAILING_NOTE_NUMBER = re.compile(r"(?<=[.!?»«“”\"’'])(?<!\d[.,])\d{1,3}$")


# Numbered heading at the start of a paragraph: "3.4. Probleme um Welf VI." and,
# as scholarly articles number them, "2.1 Retrieval Strategies" without the
# period. Heading level = number of periods in the numbering + 1.
#
# Each group is at most two digits, which keeps a year out: a bibliography entry
# continues "… and Stéphane Clinchant. 2021. SPLADE v2: Sparse Lexical …", and a
# document with 2021 sections does not exist. Dropping the period costs the
# single-number case: "44 The Surrender of Narbonne" is Zuckerman's folio and its
# running head, not chapter 44, so a number without a period needs a subsection
# to prove it is one.
HEADING_RE = re.compile(
    r"^(?:(\d{1,2}(?:\.\d{1,2}){0,3})\.|(\d{1,2}(?:\.\d{1,2}){1,3}))\s+[A-ZÄÖÜ]"
)
HEADING_MAX_LEN = 80


# What emphasis alone is allowed to turn into a heading: a subsection ("4.1 …",
# with or without a period) or a single number *without* one ("3 Methodology", the
# way articles set them). A single number with a period stays out — "16. Jahrhundert"
# is an ordinal, and a scan whose italics are unreliable prints plenty of those.
MARKED_HEADING_RE = re.compile(
    r"^(?:(\d{1,2}(?:\.\d{1,2}){1,3})\.?|(\d{1,2}))\s+[^\W\d_]"
)

# The list bullets this corpus prints, at the head of a line. Dashes are left
# out: a line opening with one is far more often a dialogue or a dash than an
# item, and breaking there would cut prose apart.
BULLET_RE = re.compile(r"^[•▪◦‣]\s*\S")

# Imported by value so the hot line loop does not import per line.
from scriptor.reflow.headings import MARK as HEADING_MARK  # noqa: E402
from scriptor.reflow.headings import PLACED as PLACED_MARK  # noqa: E402
from scriptor.reflow.headings import read_mark  # noqa: E402
from scriptor.reflow.tables import BREAK as TABLE_BREAK  # noqa: E402
from scriptor.structure import MAX_MARKDOWN_DEPTH  # noqa: E402


# What the body reconstruction saw of each heading it set: signs for and
# against, filed under the heading's folded wording (the join the structure
# sidecar reads them by). Filled by reconstruct_body, read by the render.
HEADING_EVIDENCE: dict[str, list] = {}

_OPENS_WITH_CLOSING = re.compile(r"^[)\]}.,;:]")
# A sentence left open: the paragraph above ends on a small letter, a comma or
# a hyphen. A title, a page number or a name at its end says nothing either way.
_SENTENCE_OPEN = re.compile(r"(?:[a-zà-ÿß]|[,\-–])$")


def _heading_evidence(text: str, *, marked: bool, placed: int | None, page,
                      page_top: bool, after_blank: bool, above: str | None) -> list:
    """Signs for and against one heading line (structure.Witness)."""
    from scriptor.structure import Witness
    out = []
    if placed is None:
        out.append(Witness("typography", "set apart from the text") if marked
                   else Witness("numbered-line", "a numbered line, by its wording"))
    if page_top:
        out.append(Witness("page-top", "opens its page"))
    label = getattr(page, "label", None)
    if page_top and label and str(label).isdigit() and int(label) % 2 == 1:
        out.append(Witness("recto", f"opens recto p. {label}"))
    if after_blank:
        out.append(Witness("after-blank", "the page before is empty"))
    if _OPENS_WITH_CLOSING.match(text):
        out.append(Witness("punctuation", "opens with closing punctuation", against=True))
    if text.rstrip().endswith(","):
        out.append(Witness("punctuation", "ends in a comma", against=True))
    if above and not page_top and _SENTENCE_OPEN.search(above.rstrip()):
        out.append(Witness("runs-on", "the paragraph above ends without closing its sentence",
                           against=True))
    return out


def heading_level(line: str, *, marked: bool = False) -> int:
    """0 if not a heading, otherwise level 1-4.

    ``marked`` says the typesetter set this whole line apart (``reflow/headings``).
    That is what a single number without a period needs: by text alone it cannot
    be told from a folio in front of a running head.
    """
    if len(line) > HEADING_MAX_LEN:
        return 0
    if marked:
        m = MARKED_HEADING_RE.match(line)
        if m:
            return (m.group(1) or m.group(2)).count(".") + 1
        # Marked and unnumbered: "Abstract", "References", "A Per-Category
        # Accuracy" — the top level of their document. A line opening with a digit
        # is not one of them: "16. Jahrhundert" is an ordinal in a work title.
        return 0 if line[:1].isdigit() else 1
    m = HEADING_RE.match(line)
    if not m:
        return 0
    return (m.group(1) or m.group(2)).count(".") + 1


def _runs_on(line: str, below: str) -> bool:
    """Does the sentence ``line`` opens run on into the line below?

    Then the number in front of it numbers a paragraph, not a heading. An
    edition numbers its paragraphs so: "4. Nam sapiens retro semper" / "deus
    edidit ex se, …", "15. Viris enim reverentissimis, … eidem sacro-" /
    "sanctae Romanae ecclesiae …" (Fried, Donation of Constantine, appendix B:
    30 paragraphs set as chapters). A heading ends with its line, and what
    follows opens a sentence of its own. Only the text's own reading is
    overruled here; a line the typesetter set apart, or the placement judged,
    keeps its verdict, and so does a subsection ("3.2.1. Tragedia de cizaña
    en Desengaño de celos y …" / "…" wraps its title onto a second line,
    Libros de no poco sobresalto) -- a numbering of several levels is no
    paragraph's. What is lost is the run-in title that opens a paragraph
    ("2. The ritual oracles.—The Chaldean theurgists …", Chaldaean Oracles):
    read as a heading it was cut at the line's end, mid-sentence, and now it
    stays the paragraph it opens. A sentence that runs on into a name ("… a beatissimo
    patre nostro" / "Silvestrio summo pontifice") is not seen: text cannot
    tell that capital from a sentence's first.
    """
    below = below.lstrip()
    return bool(re.search(r"[^\W\d_]-$", line.rstrip())
                or (below[:1].isalpha() and below[:1].islower()))


def _leading(text: str, deferred: set[str]) -> int:
    """How many lines this page opens with that a stripper left for later.

    Matched by their wording rather than by the index the channel noted: the
    two strippers count in two different page lists, and what both of them
    agree on is what stands there.
    """
    k = 0
    for line in text.strip().split("\n"):
        if line.strip() not in deferred:
            break
        k += 1
    return k


# How many lines of one page may be headings by their numbering alone. A
# page that opens several such lines is a list -- notes, an index, the entries
# of a prosopography ("2. AELIANUS. Christ aus Reims ...") -- not a run of
# chapters. Only the text's own reading is overruled: a line the typesetter
# set apart, or the placement judged, keeps its verdict.
NUMBERED_PER_PAGE = 1
SHORT_TITLE = 0.7   # of the page's longest line


def _numbered_list(lines: list[str]) -> int:
    """The page's full measure where it sets more numbered lines than headings
    ever stand on one, else 0."""
    k = 0
    for ln in lines:
        text, marked, placed = read_mark(ln.rstrip())
        if not marked and placed is None and heading_level(text.strip()) == 1:
            k += 1
    if k <= NUMBERED_PER_PAGE:
        return 0
    return max(len(read_mark(ln.rstrip())[0].strip()) for ln in lines)


def _short_title(text: str, measure: int) -> bool:
    """A numbered line on a list page that still reads as a section's title:
    it stops well short of the measure and ends without punctuation ("3. Die
    Herkunft Idas von Elsdorf", Wolf, among short sections). A note or an
    entry ends in a full stop or a comma, or fills the line and runs on."""
    text = text.rstrip()
    return len(text) < SHORT_TITLE * measure and not re.search(r"[.,;:]$", text)


def _level_of(text: str, marked: bool, placed: int | None) -> int:
    """The depth of a line: the placement's, where one judged it.

    A judgement of 0 is the placement saying "not a heading" (§5.4) and
    outranks the text, which would read Bauer's eleven theses as four levels
    down. Where nothing judged the line, the text decides as it always did.
    """
    return placed if placed is not None else heading_level(text, marked=marked)


def reconstruct_body(
    pages: list[Page],
    threshold: int,
    audit: dict[str, list[int]] | None = None,
) -> tuple[list[str], list[dict[FnKey, str]], list[dict[int, FnKey]], list[int]]:
    """
    Returns a list of paragraph strings (body, with [p.NN] markers and
    [NN] footnote markers), and in parallel, per paragraph, a dict with the
    associated footnote texts and a heading level (0 = normal paragraph).

    Footnotes whose marker was not found on the page (OCR error at the
    marker, not at the definition) are appended to the relevant paragraph
    at the end of the page, so they are not lost. The affected pages are
    additionally recorded in `audit[page_num] = [nums…]`.
    """
    if audit is None:
        audit = {}
    previous_blank = False
    paragraphs: list[str] = []
    para_footnotes: list[dict[FnKey, str]] = []
    # Per paragraph: which [N] occurrence (counted left to right, 0-based) belongs
    # to which footnote. The occurrence index is what disambiguates two notes that
    # print the same number on different pages; the number in the text cannot.
    para_occurrences: list[dict[int, FnKey]] = []
    para_levels: list[int] = []

    cur_chunks: list[str] = []                 # word blocks of the current paragraph
    cur_fn: dict[FnKey, str] = {}              # footnotes of this paragraph
    cur_occ: dict[int, FnKey] = {}             # marker occurrence -> footnote
    occ_index = 0                              # [N] occurrences seen in this paragraph
    pending_hyphen = False                     # previous chunk ends on a line-break hyphen
    short_lines_only = False                   # every line of the running paragraph was short
    pending_page_marker: str | None = None     # [p. NN] not yet inserted
    last_text_para: int | None = None          # index of the last paragraph with text

    def end_paragraph(level: int = 0):
        nonlocal cur_chunks, cur_fn, cur_occ, occ_index, pending_hyphen, last_text_para
        text = "".join(cur_chunks).strip()
        text = re.sub(r"[ \t]+", " ", text)
        if text:
            paragraphs.append(text)
            para_footnotes.append(cur_fn)
            para_occurrences.append(cur_occ)
            para_levels.append(level)
            last_text_para = len(paragraphs) - 1
            cur_fn = {}
        # A paragraph with no text is not emitted, so the notes parked on it
        # have not been placed yet: they wait for the next paragraph that is.
        # The rescue below parks a note-only page's definitions exactly here,
        # and an empty line or a chapter heading on the following page used to
        # wipe them (Baltrusch lost all but the last of a run of note pages).
        cur_chunks = []
        cur_occ = {}
        occ_index = 0
        pending_hyphen = False
        # Do NOT reset pending_page_marker: a page marker not yet placed (e.g.
        # because the first body line after the removed running head is empty)
        # must be kept until the first word. It is consumed exclusively by
        # flush_page_marker, or reset (overwritten) at the start of each page.

    def flush_page_marker():
        nonlocal pending_page_marker
        if pending_page_marker is None:
            return
        if cur_chunks:
            cur_chunks.append(" ")
        cur_chunks.append(pending_page_marker)
        pending_page_marker = None

    def place_marker_block():
        """Set the pending page marker as a block of its own (spec §4.2).

        A page that turns between two blocks -- paragraphs, a heading and its
        text -- has its marker on a line of its own, in front of the block
        that opens the page. Glued to that block, it stood behind a heading
        that opened the page, and every consumer had to know that the marker
        after a heading addresses the heading too.

        Notes still parked here come from a page before this one that had no
        text of its own (a page of nothing but notes). The block takes them:
        their synthetic anchors belong immediately before this marker (spec
        §4.3, rule 2), which is where they stood when the marker opened the
        next paragraph. Waiting for that paragraph instead put them behind
        the marker, on the wrong page, after the anchors of the new one.
        """
        nonlocal pending_page_marker, cur_fn
        if pending_page_marker is None:
            return
        # Only notes of earlier pages: this page's markers are registered
        # before its first word is set, and they stay with its text.
        parked = {k: v for k, v in cur_fn.items() if k[0] < page_pos}
        paragraphs.append(pending_page_marker)
        para_footnotes.append(parked)
        para_occurrences.append({})
        para_levels.append(0)
        cur_fn = {k: v for k, v in cur_fn.items() if k not in parked}
        pending_page_marker = None

    def append_word_segment(seg: str):
        """Append with correct handling of a line-break hyphen and any
        pending page marker."""
        nonlocal pending_hyphen
        if not seg:
            return
        if pending_hyphen:
            pending_hyphen = False
            # The marker waits for the broken word to be whole, and not one
            # word longer: a segment is a whole line, so flushing after it
            # hands the first line of the new page to the page before it.
            head, _, rest = seg.partition(" ")
            cur_chunks.append(head)           # no space, completes the word
            # A dash between blanks goes with the words before it: no page
            # opens with one.
            dash = _LEAD_DASH.match(rest)
            if dash:
                cur_chunks.append(" " + dash.group(1))
                rest = rest[dash.end():]
            flush_page_marker()
            if rest:
                cur_chunks.append(" " + rest)
        else:
            if cur_chunks:
                dash = _LEAD_DASH.match(seg) if pending_page_marker else None
                if dash:
                    cur_chunks.append(" " + dash.group(1))
                    seg = seg[dash.end():]
                flush_page_marker()
                if seg:
                    cur_chunks.append(" ")
            else:
                place_marker_block()
            cur_chunks.append(seg)

    # The page position within this reconstruction, not Page.index: the key only
    # has to separate two pages of this run, and depending on a field some callers
    # never populate would let the collision back in unnoticed.
    for page_pos, p in enumerate(pages):
        # A page without body still counts when it carries notes: an endnote
        # page set in small type under its running head reaches us as nothing
        # but definitions, and skipping it skipped the rescue at its end too.
        # Baltrusch lost 33 pages of notes that way.
        if p.mode != "main" or (not p.body_lines and not p.footnotes and not p.notes_part):
            previous_blank = not p.body_lines and not p.footnotes and not p.notes_part
            continue
        after_blank, previous_blank = previous_blank, False

        # Note the page marker; insert it after any word left open. A page
        # without body has no word for it to stand before -- left pending, it
        # would be placed on the next page, and where that page has no label of
        # its own, its text would be cited under this one.
        if p.label is not None and (p.body_lines or p.notes_part):
            pending_page_marker = f"[p. {p.label}]"

        # A confirmed chapter start: close whatever paragraph is running and
        # set the title as its own heading block. The heading opens the page,
        # so the page marker stands in front of it, on a line of its own --
        # never pulled into the heading line. Where the heading stands in the
        # body it is rendered from there, with the depth the placement gave
        # it; naming it here as well would print it twice.
        if p.heading and not p.heading_in_body:
            end_paragraph()
            place_marker_block()
            cur_chunks.append(p.heading)
            end_paragraph(level=1)

        seen_this_page: set[int] = set()
        paragraphs_before_page = len(paragraphs)

        n = len(p.body_lines)
        listed = _numbered_list(p.body_lines)
        for i, ln in enumerate(p.body_lines):
            # Both marks travel with the line and never into the text: the one
            # the typesetter's measurements left, and the placement's verdict
            # with the depth it decided on (reflow/headings.py).
            stripped, marked, placed = read_mark(ln.rstrip())
            if not stripped.strip():
                # Empty line in the middle of the body -> end of paragraph
                end_paragraph()
                continue

            # A section break printed as marks on a line of their own: a block
            # of its own, in the form of Markdown's thematic break.
            if _SECTION_LINE.match(stripped) and not pending_hyphen:
                end_paragraph()
                place_marker_block()
                cur_chunks.append("* * *")
                end_paragraph()
                continue

            # A line the typesetter set apart continues nothing: it closes the
            # paragraph still running. Columns end mid-sentence often enough that
            # requiring an empty paragraph would swallow half the headings.
            if marked and not pending_hyphen and cur_chunks:
                if _level_of(stripped, True, placed) > 0:
                    saved_marker = pending_page_marker
                    pending_page_marker = None
                    end_paragraph()
                    pending_page_marker = saved_marker

            # A bullet opens an item, and an item is a paragraph. Without this the
            # first item of a list runs on from the sentence that introduces it —
            # the bullet shares its printed line with its own text, so no line
            # break marks the boundary the way it does for every item after it.
            if BULLET_RE.match(stripped) and cur_chunks and not pending_hyphen:
                saved_marker = pending_page_marker
                pending_page_marker = None
                end_paragraph()
                pending_page_marker = saved_marker

            # Numbered heading at the start of a paragraph (only if no word is
            # still open and no paragraph is running) -> its own block.
            # A marker still pending means no word of this page stands yet:
            # the heading opens the page, and the marker goes in front of it
            # as a block of its own, never into the heading line.
            if not cur_chunks and not pending_hyphen:
                lvl = _level_of(stripped, marked, placed)
                if (lvl == 1 and placed is None and not marked and i + 1 < n
                        and _runs_on(stripped, read_mark(p.body_lines[i + 1])[0])):
                    lvl = 0
                if (lvl == 1 and placed is None and not marked and listed
                        and not _short_title(stripped, listed)):
                    lvl = 0
                if lvl > 0:
                    from scriptor.reflow.outline import fold as _fold
                    top = not any(read_mark(x)[0].strip() for x in p.body_lines[:i])
                    above = paragraphs[last_text_para] if last_text_para is not None else None
                    HEADING_EVIDENCE.setdefault(_fold(stripped), _heading_evidence(
                        stripped, marked=marked, placed=placed, page=p, page_top=top,
                        after_blank=after_blank and top, above=above))
                    place_marker_block()
                    cur_chunks.append(stripped)
                    end_paragraph(level=lvl)
                    continue

            # Line-break hyphen at the end? (only if the next line does NOT
            # start with 'und/oder/...' — otherwise it's a compound hyphen)
            ends_hyphen = (
                len(stripped) >= 2 and stripped.endswith("-")
                and stripped[-2].isalpha()
            )
            if ends_hyphen and i + 1 < n:
                if is_hard_hyphen(stripped, p.body_lines[i + 1]):
                    ends_hyphen = False
            content = stripped[:-1] if ends_hyphen else stripped

            # Register already-placed [NN] markers so they migrate to the end of
            # the paragraph. Every occurrence is counted, whether or not this page
            # defines that number, so the index stays aligned with the [N] matches
            # the renderer will walk over the finished paragraph text.
            for m in PLACED_MARKER_RE.finditer(content):
                num = placed_number(m)
                if num in p.footnotes:
                    key = (page_pos, num)
                    cur_fn[key] = p.footnotes[num]
                    cur_occ[occ_index] = key
                    seen_this_page.add(num)
                occ_index += 1

            if not cur_chunks:
                short_lines_only = True
            short_lines_only = short_lines_only and len(stripped) <= threshold
            append_word_segment(content)

            if ends_hyphen:
                pending_hyphen = True
            else:
                pending_hyphen = False
                # Paragraph-end heuristic: short line + sentence-end punctuation.
                # Even the last line of a page may end a paragraph — if it really
                # was a paragraph, this ends it here; if not, the next paragraph
                # simply continues on the following page (in practice this
                # happens less often than genuine paragraph ends at the page foot).
                # Markers sit after the closing punctuation; strip them for the
                # check, but keep their length out of the width measure too —
                # "[N]" is not printed on the page.
                # Asking the line below whether it opens lowercase was tried and
                # dropped: an index ("v. Tours", "a. 1066"), a Greek quotation
                # and a list of "les nautae" open lowercase too (Kern, Waltzing).
                # A title carries no flattened note number: the quote has to end
                # the line itself ("this "hieratic'1" is Lewy's OCR, no title).
                unmarked = _TRAILING_MARKERS.sub("", stripped)
                bare = _TRAILING_NOTE_NUMBER.sub("", unmarked)
                if len(bare) <= threshold and (
                        SENT_END.search(bare)
                        or (short_lines_only and _CLOSING_QUOTE.search(unmarked))):
                    end_paragraph()

        # A page of the notes part whose notes have all left: nothing of it
        # but a head, or nothing at all. Its marker stands as a block of its
        # own, so that the part keeps every page it was printed on.
        if p.notes_part and pending_page_marker is not None:
            end_paragraph()
            flush_page_marker()
            end_paragraph()

        # End of page: rescue this page's unanchored footnotes.
        # They land in the last-touched paragraph (open, or last closed
        # during this page). The renderer appends them as a hanging
        # reference — so they are not lost.
        unclaimed = sorted(set(p.footnotes) - seen_this_page)
        if unclaimed:
            # The rescue is not conditional on the page having a label. It used
            # to be, because this same branch files the page in the audit under
            # its label -- so a page nobody could name lost its notes outright.
            # Two of the sixteen corpus volumes yield no page label at all, and
            # every unclaimed note in them went the same way, silently. Where
            # there is no label the audit falls back to the physical position:
            # less useful to a reader than a printed number, and the only handle
            # a page like that has.
            audit[p.label if p.label is not None else f"phys. {p.index}"] = unclaimed
            if cur_chunks:
                target = cur_fn
            elif last_text_para is not None and last_text_para >= paragraphs_before_page:
                # The last paragraph with text closed on this page; a marker
                # block standing after it is not a paragraph a note hangs on.
                target = para_footnotes[last_text_para]
            else:
                # Page contains only footnote definitions without its own body
                # (or the body only continues an already-closed paragraph
                # from the previous page) — attach to the next paragraph.
                target = cur_fn
            for num in unclaimed:
                target[(page_pos, num)] = p.footnotes[num]

    end_paragraph()
    # Notes still parked when the document ends had no next paragraph to wait
    # for (a note-only page closing the volume); they go to the last one.
    if cur_fn and para_footnotes:
        para_footnotes[-1].update(cur_fn)
    return paragraphs, para_footnotes, para_occurrences, para_levels


def _local_view(fns: dict[FnKey, str]) -> dict[int, str]:
    """The printed footnote numbers of a paragraph, as the confidence layer sees
    them. Where a paragraph spans a page break and both pages print the same
    number, the entries merge; the texts stay distinct in ``fns``."""
    return {num: text for (_pg, num), text in fns.items()}


def _physical_view(fns: dict[FnKey, str], pages: list[Page]) -> dict[int, int]:
    """A printed footnote number of a paragraph -> the physical page it is
    printed on. A number that two pages of the paragraph print is left out:
    which page holds the lost marker is then not known."""
    seen: dict[int, set[int]] = {}
    for pos, num in fns:
        if 0 <= pos < len(pages):
            seen.setdefault(num, set()).add(pages[pos].index)
    return {num: next(iter(idx)) for num, idx in seen.items() if len(idx) == 1}


def image_witness(src: Path, pages: list[Page]):
    """The second readings in ``<src>/image/`` as a witness for orphaned
    footnote markers, or None where there are none (reflow/witness.py)."""
    from scriptor.reflow import witness as witness_mod

    images = witness_mod.load(src)
    asked = witness_mod.load_asked(src)
    if not images and not asked:
        return None
    info = {p.index: (sorted(p.footnotes), "\n".join(p.body_lines))
            for p in pages if p.index in images}
    found = witness_mod.ImageWitness.build(images, info, asked)
    if images:
        placed = sum(len(v) for v in found.placements.values())
        print(f"Page image: {plural(len(images), 'page')} read again, "
              f"{plural(placed, 'raised mark')} paired with a footnote", file=sys.stderr)
    if asked:
        print(f"Page image: {plural(sum(map(len, asked.values())), 'answer')} of a vision "
              f"model on {plural(len(asked), 'page')}", file=sys.stderr)
    return found or None


def document_evidence(pages: list[Page], threshold: int, profile=None):
    """Count, over the whole document, which glyph stands for which digit.

    Reconstructs a second time on purpose: the statistics must span every main
    paragraph, not only the group being rendered, and they must be a pure function
    of the page models. Same pages, same evidence, same output, same decision file.

    ``profile`` adds pseudo-observations from volumes a human already corrected —
    an explicit input, so the run stays reproducible. See ``reflow/profile.py``.
    """
    from scriptor.reflow.confidence import collect_evidence

    # The whole-document pass is where a run's heading evidence starts afresh;
    # the renders by group that follow only add what this pass already saw.
    HEADING_EVIDENCE.clear()
    paras, fns, _occs, _levels = reconstruct_body(pages, threshold)
    pseudo = profile.pseudo_counts() if profile else None
    return collect_evidence(paras, [_local_view(f) for f in fns], pseudo=pseudo)


def apply_decisions(
    paragraphs: list[str],
    para_footnotes: list[dict[FnKey, str]],
    para_occurrences: list[dict[int, FnKey]],
    decisions,
    evidence=None,
) -> tuple[list[str], list[dict[int, FnKey]]]:
    """Place a real marker wherever the human accepted a candidate glyph.

    The glyph is what OCR made of the superscript digit, so it is *replaced* by
    the marker rather than kept beside it. Inserting a marker shifts the [N]
    occurrences after it, so ``para_occurrences`` is rebuilt from the offsets —
    getting this wrong would reassign footnotes to the wrong pages, which is the
    very failure ``FnKey`` exists to prevent.

    ``evidence`` must be the same one the decision file was written from, or
    "cand 1" would name a different glyph than the one the human chose.

    A decision that no longer matches a candidate is reported, never guessed.
    """
    from scriptor.reflow.confidence import analyse_paragraph, pages_in_force

    new_paragraphs = list(paragraphs)
    new_occurrences = list(para_occurrences)
    opening = pages_in_force(paragraphs)

    for i, (para, fns, occs) in enumerate(zip(paragraphs, para_footnotes, para_occurrences)):
        local = _local_view(fns)
        claimed = set(occs.values())
        replacements: list[tuple[tuple[int, int], int, FnKey]] = []

        for a in analyse_paragraph(para, local, evidence=evidence, page=opening[i]):
            ref = (a.page, a.fn_num)
            index = decisions.accepted.get(ref)
            witnessed = False
            if index is None:
                # The page image read the number itself, raised, at a word end,
                # between the markers before and after it, or two witnesses of
                # the image name the same place (reflow/witness.py). That is the
                # evidence a text-layer marker carries; it is placed unless a
                # decision names another candidate.
                from scriptor.reflow.witness import PLACED

                if not (len(a.candidates) == 1 and a.candidates[0].reason in PLACED):
                    continue
                index, witnessed = 1, True
            if not a.candidates or not 1 <= index <= len(a.candidates):
                decisions.unmatched.append(ref)
                continue
            # Which footnote of ``fns`` is this? The one with that printed number
            # that no marker has claimed yet. Two unclaimed notes with the same
            # number in one paragraph cannot be told apart — report, do not pick.
            keys = [k for k in fns if k[1] == a.fn_num and k not in claimed]
            if len(keys) != 1:
                decisions.unmatched.append(ref)
                continue
            replacements.append((a.candidates[index - 1].span, a.fn_num, keys[0]))
            (decisions.witnessed if witnessed else decisions.applied).append(ref)

        if not replacements:
            continue

        # Existing markers keep their key; accepted candidates add one. Ordering
        # by offset reproduces the order the renderer will walk the new text in.
        existing = [
            (m.start(), occs.get(pos))
            for pos, m in enumerate(PLACED_MARKER_RE.finditer(para))
        ]
        added = [(span[0], key) for span, _num, key in replacements]
        ordered = sorted(existing + added, key=lambda t: t[0])
        new_occurrences[i] = {
            pos: key for pos, (_off, key) in enumerate(ordered) if key is not None
        }

        text = para
        for (start, end), num, _key in sorted(replacements, key=lambda r: r[0][0], reverse=True):
            text = text[:start] + f"[{num}]" + text[end:]
        new_paragraphs[i] = text

    return new_paragraphs, new_occurrences


# ----------------------------------------------------------------------
# 5) Region-specific renderers
# ----------------------------------------------------------------------

VERSAL_RE = re.compile(r"^[A-ZÄÖÜ]{2,}")
CAP_RE = re.compile(r"^[A-ZÄÖÜ][a-zäöü]")


def format_paragraph_txt(para: str, fns: dict[FnKey, str], level: int) -> str:
    """TXT mode: paragraph + footnotes indented at the end of the paragraph.

    Ordered by page, then by the number printed on that page; the number shown is
    the printed one, so it can be checked against the scan.
    """
    out = [para]
    for (_page, num) in sorted(fns):
        out.append(f"{INDENT}[{num}] {fns[(_page, num)]}")
    return "\n".join(out)


# Literal * and _ in the source text (FineReader renders the ʿayn of Arabic
# transliterations as an asterisk: "*Abbasid") would pair up into Markdown
# emphasis — the characters vanish from the reading view and the text between
# them turns italic. Escaped, they stay visible verbatim. Our own constructs
# ([^N], [p. …], leading #) never contain these characters.
_MD_LITERALS = re.compile(r"[*_]")


def escape_md(text: str) -> str:
    if text == "* * *":
        # A section break (spec §4.10) is Markdown, not text.
        return text
    return _MD_LITERALS.sub(lambda m: "\\" + m.group(0), text)


# One pass over synthetic-anchor sentinels and placed [N] markers together, so
# global numbers are assigned in final reading order and the definitions stay
# in anchor order. Group 1 is the sentinel index, group 2 the printed number.
_COMBINED_MARKER_RE = re.compile("\x00(\\d+)\x00|" + PLACED_MARKER_RE.pattern)


def format_paragraph_md(
    para: str,
    fns: dict[FnKey, str],
    occurrences: dict[int, FnKey],
    level: int,
    state: dict,
    page_order: dict[str, int] | None = None,
    depths: list[tuple[int, str]] | None = None,
) -> str:
    """
    MD mode: [N] markers in the paragraph text become [^G] Pandoc markers with
    global numbering (because Markdown footnote IDs must be unique across the
    whole document — Hechberger's per-chapter reset would otherwise break this).
    The defs are collected in state["defs"] and emitted at the end of the
    document. Headings (level > 0) get a leading #.

    Each [N] is resolved by its *position*, not by the number it shows: within one
    paragraph the same number can belong to two different footnotes, one per page.
    ``occurrences`` maps the position to the footnote; positions it does not cover
    are markers this page never defined, and they are left untouched.

    Footnotes whose marker was not found in the text get a synthetic anchor at
    the upper bound of the interval in which the lost marker can lie
    (PREPARED_FORMAT_SPEC §4.3): before the next placed marker of the same
    page where one follows, otherwise before the first marker of a following
    page (``page_order``: printed label -> page position, same positions as
    the FnKey page component), otherwise at the end of the paragraph. Several
    anchors sharing a bound stand there in ascending printed-number order.
    """
    para = escape_md(para)

    placed_keys = set(occurrences.values())
    hanging = [k for k in sorted(fns) if k not in placed_keys]
    sentinel_keys: list[FnKey] = []
    if hanging:
        marker_starts = [m.start() for m in PLACED_MARKER_RE.finditer(para)]
        page_marks = list(PAGE_MARKER_RE.finditer(para))
        bounds: list[tuple[int, int, FnKey]] = []
        for key in hanging:
            pg, num = key
            offset = len(para)
            same_page = [
                marker_starts[i]
                for i, k in occurrences.items()
                if k[0] == pg and k[1] > num and i < len(marker_starts)
            ]
            if same_page:
                offset = min(same_page)
            else:
                for m in page_marks:
                    later = (page_order or {}).get(m.group(1))
                    if later is not None and later > pg:
                        offset = m.start()
                        break
            bounds.append((offset, num, key))
        ordered = sorted(bounds)
        sentinel_keys = [key for _off, _num, key in ordered]
        for i in range(len(ordered) - 1, -1, -1):
            offset = ordered[i][0]
            para = para[:offset] + f" \x00{i}\x00" + para[offset:]

    num_map: dict[FnKey, int] = {}
    seen = 0

    def assign(key: FnKey, synthetic: bool = False) -> int:
        if key not in num_map:
            state["counter"] += 1
            num_map[key] = state["counter"]
            state["defs"].append(f"[^{state['counter']}]: {escape_md(fns[key])}")
            if "notes" in state and "group" in state:
                state["notes"].append(
                    (state["counter"], state["group"][key[0]], key[1], synthetic))
        return num_map[key]

    def repl(m: re.Match) -> str:
        nonlocal seen
        if m.group(1) is not None:
            return f"[^{assign(sentinel_keys[int(m.group(1))], synthetic=True)}]"
        position = seen
        seen += 1
        key = occurrences.get(position)
        if key is None:
            return m.group(0)
        return f"[^{assign(key)}]"

    new_para = _COMBINED_MARKER_RE.sub(repl, para)
    # The sentinel carries a leading space; collapse the doubling where the
    # insertion point already had one, and trim the cases at either end (a
    # synthetic anchor in front of the marker block opening a page).
    new_para = re.sub(r" {2,}", " ", new_para).strip()

    if level > 0:
        # Six is all Markdown has, and a volume may divide deeper (Bauer prints
        # seven). The line is flattened, the true depth is noted for the
        # structure sidecar, which is the one place that can carry it (§8.3).
        if depths is not None:
            depths.append((level, new_para))
        return ("#" * min(level, MAX_MARKDOWN_DEPTH)) + " " + new_para
    if _LEADING_HASH.match(new_para):
        # Text that opens with a hash is not a heading (spec §4.5). It used to
        # hide behind the page marker opening its paragraph; since the marker
        # stands as a block of its own (§4.2), it would read as one (Wolf's
        # contents, "# 9** Zur Kontroverse ...").
        return "\\" + new_para
    return new_para


_LEADING_HASH = re.compile(r"#{1,6}(?:[ \t]|$)")


def render_main(
    pages: list[Page],
    threshold: int,
    fmt: str,
    state: dict,
    audit: dict[str, list[int]],
    annotator=None,
    decisions=None,
    evidence=None,
    depths: list[tuple[int, str]] | None = None,
) -> list[str]:
    paras, fns, occs, levels = reconstruct_body(pages, threshold, audit)
    if decisions is not None and (decisions or getattr(evidence, "witness", None)):
        # Before the annotator: a footnote whose marker has just been placed is no
        # longer uncertain, so it must not be flagged again.
        paras, occs = apply_decisions(paras, fns, occs, decisions, evidence)
    if annotator is not None:
        # The confidence layer reasons about the numbers printed on the page, so
        # it gets the printed-number view. Where a paragraph spans a page break and
        # both pages print the same number, the views merge — the layer then simply
        # sees the number as present and does not flag it. Under-flagging, not
        # corruption: the texts themselves stay distinct in ``fns``.
        from scriptor.reflow.confidence import pages_in_force

        paras = [
            annotator.annotate(p, _local_view(f), evidence, page, _physical_view(f, pages))
            for p, f, page in zip(paras, fns, pages_in_force(paras))
        ]
    if fmt == "md":
        # Printed label -> page position, aligned with the FnKey page component
        # (reconstruct_body enumerates this same list). First occurrence wins.
        page_order: dict[str, int] = {}
        for i, p in enumerate(pages):
            if p.label is not None:
                page_order.setdefault(p.label, i)
        # The FnKey's page component counts in this group; the notes sidecar
        # needs the page itself.
        state["group"] = pages
        return [
            format_paragraph_md(p, f, o, lvl, state, page_order, depths)
            for p, f, o, lvl in zip(paras, fns, occs, levels)
        ]
    return [
        format_paragraph_txt(p, f, lvl) for p, f, lvl in zip(paras, fns, levels)
    ]


# A gap this wide inside a line of the front matter parts two things set
# side by side on one height -- a series' name left and right of its emblem
# -- that the text layer joined into one line.
_FRONT_GAP = re.compile(r"\s{4,}")


def render_frontmatter(pages: list[Page]) -> list[str]:
    """Front matter: original lines preserved, one block per page (§4.4: in
    the front-matter region a line is a line). Two things the text layer
    joined across a wide gap become two lines."""
    blocks: list[str] = []
    for p in pages:
        if not p.body_lines:
            continue
        # The marker is a block of its own (spec §4.2): on the line above
        # the page's lines it would be the first line of their paragraph.
        marker = f"[p. {p.label}]\n\n" if p.label is not None else ""
        lines = [part for line in p.body_lines for part in _FRONT_GAP.split(line.strip())]
        blocks.append(marker + "\n".join(lines).rstrip())
    return blocks


def render_entries(pages: list[Page], start_re: re.Pattern[str]) -> list[str]:
    """
    List-like region (bibliography, index, abbreviations).
    An entry = a contiguous block starting with start_re;
    following lines are appended dehyphenated.
    """
    entries: list[str] = []
    cur: list[str] = []
    pending_hyphen = False
    pending_page: str | None = None

    def flush():
        nonlocal cur, pending_hyphen
        if cur:
            entries.append("".join(cur).rstrip())
        cur = []
        pending_hyphen = False

    def append_seg(seg: str):
        nonlocal pending_hyphen, pending_page
        if not seg:
            return
        if pending_hyphen:
            cur.append(seg)
            pending_hyphen = False
        else:
            if cur:
                cur.append(" ")
            cur.append(seg)
        if pending_page is not None:
            cur.append(" " + pending_page)
            pending_page = None

    for p in pages:
        if p.label is not None:
            pending_page = f"[p. {p.label}]"
        n = len(p.body_lines)
        for i, ln in enumerate(p.body_lines):
            stripped = ln.rstrip()
            if not stripped.strip():
                continue
            if start_re.match(stripped) and not pending_hyphen:
                flush()
            ends_hyphen = (
                len(stripped) >= 2 and stripped.endswith("-")
                and stripped[-2].isalpha()
            )
            if ends_hyphen and i + 1 < n:
                if is_hard_hyphen(stripped, p.body_lines[i + 1]):
                    ends_hyphen = False
            content = stripped[:-1] if ends_hyphen else stripped
            append_seg(content)
            pending_hyphen = ends_hyphen
    flush()
    return entries


def _list_starts(pages: list[Page], i: int, j: int) -> int:
    """Where the run of contents pages ``pages[i:j]`` opens its second list.

    A contents runs over several pages and heads each of them with the same
    words; that is one list. A volume that follows its contents with a list of
    figures prints a different name over it, and that is where one list ends
    and the next begins -- the only thing in the text that says so. The name
    of the second need not name a region: an "Abbildungsverzeichnis" is a list
    of its own and the region vocabulary knows no region for it (Anhang B1).
    """
    from scriptor.reflow.chapters import list_openings

    opens = list_openings(pages[i:j])
    return i + min(opens) if opens else j


def render_book(
    pages: list[Page],
    threshold: int,
    fmt: str = "txt",
    annotator=None,
    decisions=None,
    evidence=None,
    chunking_strategy: str | None = None,
    pagination: str | None = None,
    structure=None,
    notes: list | None = None,
) -> tuple[str, dict[str, list[int]]]:
    """Group pages by mode in source order and render each group accordingly.

    Returns the rendered document plus an audit dict of pages on which at
    least one footnote definition had no marker in the body.

    ``notes``, where given, receives one (document-wide id, anchor page,
    printed number, synthetic anchor?) per footnote, in id order -- what the
    notes sidecar is written from (``notes_sidecar``).

    ``structure`` is called with the finished body and the depth of every
    heading the render wrote, in document order, and answers the ``structure:``
    line of the metadata block. It is a callback because the two can only be
    had in this order: the depths are known when the last heading is written,
    and the block is prepended after that.
    """
    from scriptor.reflow.toc import render_toc, inject_page_anchors

    if evidence is None:
        # Pass one over the whole document, so a glyph the book repeats is known
        # before the first paragraph is scored. Callers that render twice should
        # compute it once and pass it, or the two renders could rank candidates
        # differently.
        evidence = document_evidence(pages, threshold)

    out_blocks: list[str] = []
    # (true depth, heading text) in document order, one per '#' line written.
    depths: list[tuple[int, str]] = []
    state: dict = {"counter": 0, "defs": []}
    if notes is not None:
        state["notes"] = notes
    audit: dict[str, list[int]] = {}
    available_pages = {p.label for p in pages if p.label is not None}
    anchor_targets: set[str] = set()
    i = 0
    # Groups break on the region as well as on the mode, so that a region
    # starting inside a stretch of prose gets its own marker: Bauer's
    # bibliography is set like the body around it and would otherwise pass
    # unannounced. A region boundary is a real boundary — no paragraph runs
    # across it — so splitting there costs the renderer nothing.
    from scriptor.reflow.regions import marker as region_marker

    emitted_region: str | None = None
    split_contents = 0
    while i < len(pages):
        mode = pages[i].mode
        region = pages[i].region
        j = i
        if mode == "toc":
            # A contents is one list and prints one heading over it. Its pages
            # can fall on both sides of a region boundary — the front-matter
            # zone reaches a tenth of the way into a volume (regions.py:561)
            # and Bauer's contents is longer than that — and breaking the
            # group there rendered "## Contents" three times over ten pages.
            # The region of a contents page is `contents`; how many pages the
            # zone had put elsewhere is reported rather than shown.
            while j < len(pages) and pages[j].mode == mode:
                j += 1
            j = _list_starts(pages, i, j)
            split_contents += sum(1 for p in pages[i:j] if p.region != region)
            region = "contents"
        else:
            while (j < len(pages) and pages[j].mode == mode
                   and pages[j].region == region):
                j += 1
        group = pages[i:j]

        # md only: the TXT profile is for reading, not for consuming. "main"
        # is the default a consumer assumes anyway (§4.4), so announcing it
        # before anything else was announced would be noise.
        if fmt == "md" and region is not None and region != emitted_region:
            if not (emitted_region is None and region == "main"):
                out_blocks.append(region_marker(region))
            emitted_region = region

        if mode == "main":
            out_blocks.extend(
                render_main(
                    group, threshold, fmt, state, audit, annotator, decisions, evidence,
                    depths,
                )
            )
        elif mode in ("frontmatter", "raw"):
            out_blocks.extend(render_frontmatter(group))
        elif mode == "toc":
            tr = render_toc(group, available_pages)
            out_blocks.extend(tr.blocks)
            # The list prints its own name over it, and that name is a '#' line
            # like any other: the structure counts it where it stands.
            if tr.blocks and tr.blocks[0].startswith("#"):
                marks, _, text = tr.blocks[0].partition(" ")
                depths.append((len(marks), text))
            anchor_targets |= tr.anchor_targets
        elif mode == "entries-versal":
            out_blocks.extend(render_entries(group, VERSAL_RE))
        else:
            out_blocks.extend(render_frontmatter(group))

        i = j

    if split_contents:
        print(
            f"Contents pages the front-matter zone named otherwise: "
            f"{split_contents} (rendered as one list under one heading)",
            file=sys.stderr,
        )
    result = "\n\n".join(out_blocks).rstrip()
    if fmt == "md" and state["defs"]:
        result += "\n\n" + "\n\n".join(state["defs"])
    if fmt == "md" and anchor_targets:
        result = inject_page_anchors(result, anchor_targets)
    # The internal marks are resolved here, where every render path meets. The
    # heading marks are dropped (reconstruct_body has read them off the lines
    # they belong to, and the placement's carries its depth digit with it); a
    # folded table's row breaks become the newlines they stand for, and the
    # table needs a blank line around it to be one in Markdown.
    result = result.replace(HEADING_MARK, "").replace(RAISED, "").replace(CONTINUES, "")
    result = re.sub(rf"{PLACED_MARK}\d", "", result)
    depths = [(d, re.sub(rf"{PLACED_MARK}\d", "", t.replace(HEADING_MARK, "")))
              for d, t in depths]
    if TABLE_BREAK in result:
        result = re.sub(
            rf"[ \t]*{TABLE_BREAK}[ \t]*", "\n", result
        )
    if fmt == "md":
        # One spacing for every reference, however it was reached: placed,
        # synthetic, or a run of them. The depths are spaced alike, since the
        # structure joins them to the '#' lines on the wording.
        result = space_note_refs(result)
        depths = [(d, space_note_refs(t)) for d, t in depths]
    # The metadata block of §4.1, last, so it stays the first thing in the
    # file: it declares which conventions the document follows, and a document
    # outlives the release notes that would otherwise say so. Callers that
    # want the bare text (golden comparisons, the TXT profile) pass nothing.
    if fmt == "md" and chunking_strategy is not None:
        from scriptor.reflow.regions import render_metadata_block
        from scriptor import notestyle

        line = structure(result, depths) if structure is not None else None
        # The anchors the print placed, not the producer: a hanging reference
        # stands where the rule of §4.3 put it, which says nothing of the volume.
        hanging = {nid for nid, _page, _num, synthetic in state.get("notes", []) if synthetic}
        first_def = re.search(r"^\[\^\d+\]:", result, re.MULTILINE)
        body = result[:first_def.start()] if first_def else result
        style = notestyle.describe(notestyle.measure(body, hanging))
        form = notestyle.describe_form(sum((p.note_forms for p in pages), Counter()))
        forms = Counter(_section_form(ln) for p in pages for ln in p.body_lines
                        if _SECTION_LINE.match(read_mark(ln.rstrip())[0]))
        breaks = forms.most_common(1)[0][0] if forms else None
        result = (render_metadata_block(chunking_strategy, pagination, line, style, form, breaks)
                  + "\n\n" + result)
    return result + "\n", audit


def heading_witness(witnesses: dict, node) -> list:
    """The witness that placed a heading of the master, for the sidecar.

    Witnesses are filed under the entry's whole wording -- designator and all,
    as the contents prints it -- so they are looked up the same way, and by
    the bare title only where the list prints none. Looked up by the title
    alone, 219 of Bauer's 222 headings stood in the sidecar without the
    witness that placed them (19.9.).
    """
    from scriptor.reflow.outline import fold

    found = witnesses.get(fold(node.text)) or witnesses.get(fold(node.title))
    seen = HEADING_EVIDENCE.get(fold(node.text)) or HEADING_EVIDENCE.get(fold(node.title)) or []
    return ([found] if found else []) + list(seen)


# ----------------------------------------------------------------------
# main
# ----------------------------------------------------------------------

def main(
    src_dir: str,
    out_path: str,
    fmt: str | None = None,
    decisions_path: str | None = None,
    profile_path: str | None = None,
    chunking_strategy: str = "scientific",
) -> list[tuple[int, int, str]]:
    """Reflow a page directory into ``out_path``; the run log goes beside it.

    Returns (physical page, printed number, class) of every footnote still
    uncertain -- where a second reading of the page image could find the lost
    marker."""
    from scriptor._runlog import run_log

    with run_log(out_path):
        return _main(src_dir, out_path, fmt, decisions_path, profile_path,
                     chunking_strategy) or []


def _load_settings(decisions_path: str | None, profile_path: str | None):
    """The decision file and the OCR profile, where given: (decisions, ocr_profile)."""
    from scriptor.reflow import decisions as decisions_mod
    from scriptor.reflow import profile as profile_mod

    decisions = (
        decisions_mod.load(decisions_path) if decisions_path else decisions_mod.Decisions()
    )
    ocr_profile = profile_mod.load(profile_path) if profile_path else None
    if ocr_profile:
        print(
            f"OCR profile: {profile_path} "
            f"({plural(len(ocr_profile.sources), 'source')}, "
            f"{plural(len(ocr_profile.digits()), 'digit')})",
            file=sys.stderr,
        )
    return decisions, ocr_profile


def _read_lines(src_dir: str, out_path: str, fmt: str | None):
    """Stage 1: the page model loaded and its printed lines rebuilt.

    Returns (src, page_models, fmt, gutter, reconstructions): the source
    directory, the backend's pages, the output format settled from the out
    path where none was given, the first measured column gutter (None for a
    single column) and one ``Reconstruction`` per page.

    Printed lines, where the backend measured them. A page whose lines carry
    no baseline is passed through unchanged — that is the TXT path, and it is
    exactly today's behaviour. Which of the two happened is reported, never
    assumed: a line-length histogram built from fragments yields plausible,
    wrong paragraphs and says nothing about it.

    Two columns share one baseline grid, so the assembly has to know about the
    lane before it clusters, not after: joining across it interleaves the two
    columns word for word. The lane is measured on each page and summarised
    over the volume, because a single page's full-width table would hide it —
    and because a scan carries its type area a little differently on the verso
    than on the recto, which swept together erases the lane altogether
    (Sigilla Veri; see reflow/columns).
    """
    from scriptor.page import load_pages
    from scriptor.reflow.textlines import reconstruct

    src = Path(src_dir)
    page_models = load_pages(src)
    print(f"Reading {plural(len(page_models), 'page')} from {src}…", file=sys.stderr)

    if fmt is None:
        fmt = "md" if out_path.lower().endswith(".md") else "txt"
    print(f"Output format: {fmt}", file=sys.stderr)

    from scriptor.reflow.columns import page_gutters

    gutters = page_gutters(page_models)
    gutter = next((g for g in gutters if g is not None), None)
    if gutter is not None:
        lanes = sorted({(g.x0, g.x1) for g in gutters if g is not None})
        where = "; ".join(f"{x0:.1f}–{x1:.1f}pt" for x0, x1 in lanes)
        print(
            f"Two-column layout: gutter at {where}"
            + (" (verso and recto differ)" if len(lanes) > 1 else "")
            + "; columns are read one after the other",
            file=sys.stderr,
        )
    reconstructions = [reconstruct(sp, gutter=g)
                       for sp, g in zip(page_models, gutters)]
    measured = sum(1 for r in reconstructions if r.measured)
    print(
        f"{measured} of {len(reconstructions)} pages reassembled from geometry",
        file=sys.stderr,
    )
    rejoined = [r.rejoined for r in reconstructions if r.rejoined]
    if rejoined:
        print(
            f"Fragments scattered off their line's baseline, put back: "
            f"{sum(rejoined)} on {plural(len(rejoined), 'page')}",
            file=sys.stderr,
        )
    counted = [r.line_numbers for r in reconstructions if r.line_numbers]
    if counted:
        print(
            f"Line numbers in the margin (an edition's count of its lines) dropped: "
            f"{sum(counted)} on {plural(len(counted), 'page')}",
            file=sys.stderr,
        )
    wide_gaps = sum(1 for r in reconstructions if r.wide_gap_lines)
    if wide_gaps:
        print(
            f"{wide_gaps} pages hold a line with a column-wide horizontal gap; "
            f"if this book is set in two columns, the reassembled lines are unreliable",
            file=sys.stderr,
        )
    return src, page_models, fmt, gutter, reconstructions


def _cut_note_blocks(reconstructions: list):
    """Stage 2: the size-verified footnote block cut off every page.

    Returns (doc_body_size, splits, fn_blocks, page_lines): the volume's body
    type size, each page's split (None where nothing was cut), each page's
    note block and each page's body lines.

    First, while lines and sizes are still parallel — the running-element
    stripper edits lines and would silently desynchronise the two. The body
    size is calibrated over the whole document: a note-heavy page's own
    dominant size would flip to the footnote size and see nothing small.
    """
    from scriptor.reflow.footnotes import dominant_size
    doc_body_size = dominant_size(
        [ln for r in reconstructions for ln in r.lines],
        [s for r in reconstructions for s in r.sizes],
    )
    if doc_body_size is not None:
        print(f"Dominant type size: {doc_body_size}pt", file=sys.stderr)
    from scriptor.reflow.footnotes import drop_note_pointers
    pointers, announced = drop_note_pointers(reconstructions, doc_body_size)
    if pointers:
        print(f"Run-over arrows of margin notes taken out: {pointers} lines",
              file=sys.stderr)
    # In reading order, carrying the highest note opened so far: a four-digit
    # number opens a page's first note only where it continues the volume's
    # numbering. Within a block, each note follows the one before it.
    splits = []
    last_note: int | None = None
    for r in reconstructions:
        split = split_small_type_block(r.lines, r.sizes, body_size=doc_body_size,
                                       last_note=last_note, indents=r.indents)
        splits.append(split)
        opened = definition_numbers(split.notes, last_note) if split else []
        if opened:
            last_note = max(last_note or 0, *opened)
    fn_blocks = [s.notes if s else None for s in splits]
    if announced:
        from scriptor.reflow.footnotes import pull_announced_notes
        pulled = pull_announced_notes(fn_blocks, announced)
        if pulled:
            print(f"Notes announced for the next page, moved back to their "
                  f"marker's page: {pulled}", file=sys.stderr)
    cut = sum(1 for s in splits if s)
    if cut:
        print(f"Footnote blocks cut by type size: {cut} pages", file=sys.stderr)
    page_lines = [s.body if s else r.lines for s, r in zip(splits, reconstructions)]
    return doc_body_size, splits, fn_blocks, page_lines


def _resolve_characters(page_lines: list, fn_blocks: list):
    """Stage 3: characters the reader never sees, resolved before anything
    reads the text. Returns (page_lines, fn_blocks), rewritten.

    A soft hyphen says where a word was broken, a zero-width mark says nothing
    at all, and a control character is a font that lost its ToUnicode table.
    Left as they are, they split words for everyone downstream -- Artificial
    Humanities came out with 1140 words in halves ("unprece- dented") because
    the de-hyphenation only ever looked for U+002D.

    Body and apparatus are learnt together and rewritten with the same
    reading: they are set in the same font, and the apparatus alone is far
    too little text to learn from.
    """
    from scriptor.reflow.characters import (
        describe as describe_characters,
        learn_broken_glyphs,
        resolve_characters,
        sets_low_quote,
    )
    glyphs = learn_broken_glyphs(page_lines + [b for b in fn_blocks if b])
    low_quote = sets_low_quote(page_lines + [b for b in fn_blocks if b])
    page_lines, char_report = resolve_characters(page_lines, glyphs, low_quote)
    if any(fn_blocks):
        resolved_blocks, block_report = resolve_characters(
            [b or [] for b in fn_blocks], glyphs, low_quote
        )
        fn_blocks = [r if b else None for r, b in zip(resolved_blocks, fn_blocks)]
        char_report.soft_hyphens += block_report.soft_hyphens
        char_report.zero_width += block_report.zero_width
        char_report.dropped += block_report.dropped
        char_report.low_quotes += block_report.low_quotes
        char_report.ligatures += block_report.ligatures
    said = describe_characters(char_report)
    if said:
        print(f"Invisible characters: {said}", file=sys.stderr)
    return page_lines, fn_blocks


def _line_structure(page_lines: list, splits: list, reconstructions: list,
                    doc_body_size, gutter):
    """Stage 4: the structure read off the printed line, while lines, sizes,
    edges and emphasis are still parallel — run-in headings cut off their
    paragraph, reference entries joined. Returns one ``PageLines`` per page.
    """
    from scriptor.reflow.textlines import PageLines

    columns = [PageLines.body(r, s, lines)
               for lines, s, r in zip(page_lines, splits, reconstructions)]

    # Run-in headings, cut off the paragraph they open. The emphasis is measured
    # on the printed line, so this has to happen while lines, sizes and edges are
    # still parallel — afterwards the heading is an ordinary numbered line and
    # ``heading_level`` reads it like any other.
    from scriptor.reflow.headings import split_emphasised_headings

    cut_headings = 0
    new_columns = []
    for page in columns:
        result = split_emphasised_headings(
            # The type size only opens a heading where the document is set in
            # columns. It is calibrated on articles, where "Abstract" is bold at
            # 10.91pt over a 9.06pt body; an OCR layer reports size and weight
            # too loosely for it — Zuckerman's front matter turns "Jan" into a
            # chapter. Numbered headings are unaffected and keep working there.
            page.lines, page.emphases, page.sizes, page.indents,
            body_size=doc_body_size if gutter is not None else None,
        )
        cut_headings += len(result[0]) - len(page.lines)
        new_columns.append(page.replaced(*result))
    columns = new_columns
    if cut_headings:
        print(
            f"Run-in headings separated from their paragraph: {cut_headings}",
            file=sys.stderr,
        )

    # A bibliography is set with a hanging indent — the entry at the column edge,
    # its continuations indented — which is the paragraph indent read backwards.
    # Joining the entries here, while lines, sizes and edges are still parallel,
    # keeps both the indent rule and the short-line rule off them.
    from scriptor.reflow.references import merge_reference_entries

    joined = merge_reference_entries(
        [(page.lines, page.sizes, page.indents) for page in columns],
        body_size=doc_body_size,
    )
    entries = sum(
        1
        for page, (after, _s, _i) in zip(columns, joined)
        for _ in range(len(page.lines) - len(after))
    )
    if entries:
        print(
            f"Reference list: {plural(entries, 'line')} joined into their entries",
            file=sys.stderr,
        )
    return [page.replaced(*cols) for page, cols in zip(columns, joined)]


def _confirm_outline(columns: list, src: Path, page_models: list):
    """Stage 5: the catalogue's outline, believed entry by entry where the
    page confirms the title, then the first-line indents marked.

    Returns (page_lines, headings_by_pos, chapter_starts, chapter_titles,
    outline_positional). The confirmed chapter starts become headings, cut off
    the body, and the chapter titles inform running-head removal — the generic
    stripper would preserve the title's own year ("… in 759") as a phantom
    folio.

    ``mark_indent_breaks`` closes the stage: it is the last consumer of the
    indent column, so it runs after the outline has cut its headings off and
    before anything else edits lines out from under it. From there on the
    lines carry their own structure, and the columns end.
    """
    from scriptor.reflow import outline as outline_mod
    page_lines = [page.lines for page in columns]
    entries = outline_mod.load_outline(src)
    pos_by_phys = {sp.index: pos for pos, sp in enumerate(page_models)}
    headings_by_pos: dict[int, str] = {}
    chapter_starts: list = []
    outline_positional: list = []
    if entries and outline_mod.credible(entries):
        # Every level, for the structure. Where a chapter opens is where the
        # printed count may jump, and publishers put "Cover" or the ISBN on
        # level 1 and the chapters below it: over the corpus, asking level 1
        # alone confirms 31 openings and asking every level confirms 112.
        # Headings are a different question and stay on level 1 below -- writing
        # a title into the author's text carries a risk that reading a position
        # does not.
        from scriptor.reflow.chapters import from_outline
        all_positional = [
            outline_mod.OutlineEntry(e.level, e.title, pos_by_phys[e.page] + 1)
            for e in entries
            if e.page in pos_by_phys
        ]
        outline_positional = all_positional
        chapter_starts = from_outline(all_positional, page_lines)
        if chapter_starts:
            from scriptor.reflow.chapters import principal_rank
            print(
                f"Chapter openings confirmed: {len(chapter_starts)} "
                f"(chapters sit on outline level {principal_rank(chapter_starts)})",
                file=sys.stderr,
            )

        level1 = [e for e in entries if e.level == 1]
        positional = [
            outline_mod.OutlineEntry(e.level, e.title, pos_by_phys[e.page] + 1)
            for e in level1
            if e.page in pos_by_phys
        ]
        confirmed = outline_mod.chapter_headings(positional, page_lines)
        for page_no, (title, k) in confirmed.items():
            columns[page_no - 1] = columns[page_no - 1].drop_front(k)
            headings_by_pos[page_no - 1] = title
        chapter_titles = [t for t, _k in confirmed.values()]
        print(
            f"Outline: {len(confirmed)} of {len(level1)} level-1 entries "
            f"confirmed as chapter starts",
            file=sys.stderr,
        )
    else:
        chapter_titles = []

    # A first-line indent is the typographic paragraph signal — it catches the
    # paragraph ends the short-line heuristic misses (a last line set at full
    # width). Injected as blank lines, which parse_page/merge already read as
    # paragraph breaks. This is the last consumer of the indent column, so it
    # runs before anything edits lines out from under it; from here on the
    # lines carry their own structure.
    from scriptor.reflow.textlines import mark_indent_breaks
    page_lines = [mark_indent_breaks(page.lines, page.indents) for page in columns]
    return (page_lines, headings_by_pos, chapter_starts, chapter_titles,
            outline_positional)


def _known_titles(page_lines: list, headings_by_pos: dict, outline_positional: list):
    """Stage 5b: what the strippers must know before they take a line.

    Returns (rescued, lists, known, heads): the channel for every number a
    stripper lifts out of a line, the positions of the volume's own contents,
    the titles the volume names, and the head-region lines held back for the
    placement.
    """
    # One channel for every number a stripper lifts out of a line it removes.
    # Four stages add to it; nothing between them has to be kept in step, and
    # the consensus reads it once at the end (reflow/rescued.py).
    from scriptor.reflow.rescued import RescuedFolios
    rescued = RescuedFolios(len(page_lines))

    # What this volume calls its own headings, read before anything strips a
    # line. A stripper about to delete a head-region line has to know whether
    # the words on it are a title the volume names: then the line is not its
    # to delete, and the placement decides later (§5.5a, reflow/heads.py).
    #
    # The contents is parsed twice, and once here, early. A provisional page
    # list is enough for it: contents_pages reads body lines, a page's heading
    # and the shape of a page, and all three are already in hand.
    from scriptor.reflow.chapters import contents_pages
    from scriptor.reflow.heads import HeadCandidates
    from scriptor.reflow.outline import KnownTitles
    from scriptor.reflow.toc import parse_toc

    early_pages = [
        Page(num=-1, body_lines=[ln for ln in lines if ln.strip()],
             heading=headings_by_pos.get(k), index=k + 1)
        for k, lines in enumerate(page_lines)
    ]
    early = contents_pages(early_pages)
    # Where the volume's own list stands. Neither stripper touches those pages
    # (running_elements.remove_running_headers), and the placement does not
    # search them: every title of the volume is printed there.
    lists = {p.index - 1 for p in early}
    known = KnownTitles(
        [e.title for e in parse_toc(early).entries]
        + [e.title for e in outline_positional]
    )
    heads = HeadCandidates(len(page_lines))
    if known:
        print(f"Titles this volume names: {len(known)} "
              f"({plural(len(early), 'contents page')}, "
              f"{plural(len(outline_positional), 'outline entry', 'outline entries')})",
              file=sys.stderr)
    return rescued, lists, known, heads


def _strip_running_elements(page_lines: list, chapter_titles: list, fn_blocks: list,
                            rescued, heads, lists: set, known):
    """Stage 6: running heads and footers removed document-wide, before
    parse_page runs.

    Returns (raw_texts, search_texts, cleaned, fn_blocks, headers,
    rescued_by_ordinal). ``raw_texts`` is the snapshot after the chapter
    running heads went and before the generic stripper ran; the chapter
    search and the placement read it (see ``_chapters_and_links``).
    """
    from scriptor.reflow import outline as outline_mod

    # Chapter running heads, removed with knowledge of the full title — the
    # generic stripper below would take the title's own year ("… in 759") for a
    # phantom folio.
    if chapter_titles:
        page_lines, contested = outline_mod.strip_running_titles(
            page_lines, chapter_titles, rescued, heads, lists)
        if contested:
            print(
                f"Chapter running heads carrying a number at both edges: "
                f"{contested} (the leading one is taken)",
                file=sys.stderr,
            )

    raw_texts = ["\n".join(lines) for lines in page_lines]
    # The channel the chapter search reads is the one it always read: without
    # the running heads strip_running_titles has just deferred. A title the
    # outline names stands on the page that opens it *and* at the head of
    # every page after it, the opening's own line having been lifted into
    # Page.heading -- so leaving those lines in would move every such find one
    # page on (chapters.from_toc, eighteen of them at De eerste minister).
    deferred = {(c.page_index, c.line_index)
                for i in range(len(page_lines)) for c in heads.at(i)}
    search_texts = [
        [line for k, line in enumerate(lines) if (i, k) not in deferred]
        for i, lines in enumerate(page_lines)
    ]

    # Remove running heads and footers document-wide, before parse_page runs.
    # Where the geometry cut an apparatus, the foot of the page went with it:
    # the running footer is then the last line of the block, not of the body.
    # It has to be detected over the whole page and removed from both halves,
    # or it becomes footnote text -- and the folio embedded in it, which is
    # the page's own number, disappears with it.
    from scriptor.reflow.running_elements import (
        remove_running_footers_from_blocks,
        strip_running_elements,
    )
    # No rescued folio is put back into the text. Each travels to the consensus
    # as a witness of its own -- ``printed-head`` at the top edge,
    # ``printed-footer`` at the foot -- so that a conflict between the page's
    # own folio and a number taken out of its furniture is settled by the
    # sequence rather than by a guard, and so that the same rescue is worth the
    # same whether or not the geometry happened to cut the apparatus.
    #
    # All four paths are heard. A page can carry two lines of furniture and they
    # do not say the same thing: Josephus and Jesus heads its pages with a
    # download banner ending in the year and with the chapter's running head
    # ending in the folio. Choosing between them here would be deciding on one
    # source while a second exists; the fit is where that belongs.
    opening_titles: list[tuple[int, str]] = []
    cleaned, headers, footers = strip_running_elements(
        raw_texts, rescued, foot_blocks=fn_blocks, known=known, heads=heads,
        lists=lists, kept=opening_titles)
    fn_blocks = remove_running_footers_from_blocks(fn_blocks, footers, rescued)
    rescued_by_ordinal = rescued.by_position()
    if headers:
        print(f"Running headers removed ({len(headers)}): {headers[:3]}", file=sys.stderr)
    if opening_titles:
        print(f"Running heads kept as the title of the page they open: "
              f"{len(opening_titles)}", file=sys.stderr)
    if footers:
        print(f"Running footers removed ({len(footers)}): {footers[:3]}", file=sys.stderr)
    return raw_texts, search_texts, cleaned, fn_blocks, headers, rescued_by_ordinal


def _parse_pages(cleaned: list, raw_texts: list, fn_blocks: list, page_models: list,
                 reconstructions: list, heads, rescued_by_ordinal: dict, headers: list,
                 headings_by_pos: dict):
    """Stage 7: every page parsed into a ``Page``, continuations reattached.

    Returns (pages, page_headers): the pages that carry anything, and the
    running head each of them carried, parallel to them.
    """
    # The running head each page carried, read off the text *before* it was
    # stripped and kept parallel to ``pages`` (parse_page drops empty pages,
    # so the raw list would drift out of step). A head like "Selected
    # Bibliography" names the region on every page of it — see reflow/regions.
    from scriptor.reflow.running_elements import header_of_page

    pages: list[Page] = []
    page_headers: list[str | None] = []
    last_note = last_read = None
    for ordinal, (text, raw, fn_block, sp, rec) in enumerate(
        zip(cleaned, raw_texts, fn_blocks, page_models, reconstructions), start=1
    ):
        deferred = {c.text.strip() for c in heads.at(ordinal - 1)}
        pg = parse_page(text, fn_block=fn_block, geometry_verified=rec.measured,
                        deferred_top=_leading(text, deferred), last_note=last_note,
                        last_read=last_read)
        if pg is not None and pg.footnotes:
            last_note = max(last_note or 0, *pg.footnotes)
            last_read = max(pg.footnotes)
        if pg is None and rescued_by_ordinal.get(ordinal):
            # The page was not empty: everything it carried was furniture, and
            # the strippers took it. That is not the same as a blank leaf, and
            # dropping it would take the label with it -- Josephus and Jesus
            # sets fourteen part-titles and chapter openings with nothing on
            # them but the download banner, and each is a page the volume
            # numbers. It survives as itself: no body, one witness, a place in
            # the sequence.
            pg = Page(num=-1, body_lines=[])
        if pg is not None:
            page_headers.append(header_of_page(raw, headers))
            pg.backend_label = sp.label
            pg.heading = headings_by_pos.get(ordinal - 1)
            # The physical page, counted over the source files. Always known,
            # even where nothing is printed on the page. It travels as
            # pages[].pos in the pagination sidecar, never as a marker in the
            # text (spec §6.3): the marker is the citation address, and there
            # is one. Archilles reads it from there as page_number.
            pg.index = ordinal
            pages.append(pg)

    reattached = attach_continuations(pages)
    if reattached:
        print(
            f"Footnote continuations reattached across page breaks: {reattached}",
            file=sys.stderr,
        )
    return pages, page_headers


def _chapters_and_links(pages: list, chapter_starts: list, raw_texts: list,
                        search_texts: list, page_models: list):
    """Stage 8: chapter openings from the contents, the outermost printed line
    of every page, and the contents' links.

    Returns (chapter_starts, contents_entries, toc_pages, raw_by_pos, edges,
    links).
    """
    from scriptor.reflow.chapters import contents_pages
    from scriptor.reflow.toc import parse_toc

    # The contents, as a second source of chapter openings — and the only one
    # that knows what those pages are *called* in print. Nine of the eighteen
    # corpus volumes carry no outline at all, and a chapter opening is the page
    # a volume most often sets without a folio, so this is where the printed
    # edge is silent and something else has to speak.
    #
    # Entries are placed by their title, never by their number: the number is a
    # printed page, and turning it into a position would need the very plan this
    # informs.
    #
    # Searched on the *raw* channel, not on the body the strippers left. A
    # chapter title is the one thing a volume prints both as a heading and as a
    # running head, so on the opening page -- the page this path exists for --
    # the generic stripper has just removed what the search is looking for.
    # ``raw_texts`` is the right snapshot: after strip_running_titles, so an
    # outline volume's heads are already gone and the search cannot land on the
    # page *after* the opening, and before strip_running_elements, so the
    # opening still spells its title out. Empty lines are dropped because
    # mark_indent_breaks injects them and match_prefix_lines only ever looks at
    # HEAD_REGION + 2 lines (outline.py) -- a blank would spend that window.
    from scriptor.reflow.chapters import first_list, from_toc

    raw_by_pos = {
        pg.index: [ln for ln in raw_texts[pg.index - 1].splitlines() if ln.strip()]
        for pg in pages
    }
    search_by_pos = {
        pg.index: [ln for ln in search_texts[pg.index - 1] if ln.strip()]
        for pg in pages
    }
    toc_pages = contents_pages(pages)
    contents_entries: list = []
    if toc_pages:
        parsed = parse_toc(toc_pages)
        # The placement hears the volume's contents, not every list behind it:
        # a list of illustrations divides nothing, and its captions are not
        # headings. The chapter search below keeps reading all of them, as it
        # always has, so the pagination verdict is told the same thing.
        contents_entries = parse_toc(first_list(toc_pages)).entries
        if parsed.entries:
            found = from_toc(
                parsed.entries,
                search_by_pos,
                {p.index for p in toc_pages},
            )
            taken = {c.pos for c in chapter_starts}
            fresh = [c for c in found if c.pos not in taken]
            if fresh:
                chapter_starts = sorted(chapter_starts + fresh,
                                        key=lambda c: c.pos)
                named = sum(1 for c in fresh if c.printed)
                print(
                    f"Contents: {len(fresh)} further chapter openings "
                    f"({named} of them naming their printed page)",
                    file=sys.stderr,
                )

    # The outermost printed line of every physical page, measured. It is what
    # lets the consensus ask a second time on the pages the narrow reading could
    # not take -- and it has to come from the page model rather than from the
    # body, because by now the running head has been stripped, and with it the
    # versal folio that shared its line.
    from scriptor.reflow.textlines import edge_lines

    edges = {
        ordinal: edge_lines(sp)
        for ordinal, sp in enumerate(page_models, start=1)
    }
    # What the contents links to, where the producer put links in. Asked only of
    # the pages that *are* a contents: an index links every page number it
    # prints, and an index line carries several, so the pairing of a line with
    # one reference no longer holds there.
    from scriptor.reflow.textlines import linked_lines

    contents_positions = {p.index for p in toc_pages}
    links = {
        sp.index: pairs
        for sp in page_models
        if sp.index in contents_positions and (pairs := linked_lines(sp))
    }
    if links:
        print(
            f"Contents links: {sum(len(v) for v in links.values())} on "
            f"{plural(len(links), 'contents page')}",
            file=sys.stderr,
        )
    return chapter_starts, contents_entries, toc_pages, raw_by_pos, edges, links


def _verdict(pages: list, chapter_starts: list, edges: dict, rescued_by_ordinal: dict,
             links: dict):
    """Stage 9: the pagination verdict, the rejected folios returned to the
    text and the confirmed ones taken out of it. Returns the verdict.

    Restoring comes before cutting: a rejected candidate goes back into the
    text, and only then is the text what the reader will see.
    """
    from scriptor.reflow.pagination.verdict import run_verdict

    verdict = run_verdict(pages, chapters=chapter_starts, edges=edges,
                          rescued=rescued_by_ordinal, links=links)
    page_col = verdict.description
    restored = restore_rejected_folios(pages)
    print(f"Page label position: {page_col}", file=sys.stderr)
    if verdict.band is not None:
        # After restoring, not before: a rejected candidate goes back into the
        # text, and only then is the text what the reader will see.
        cut = cut_confirmed_folios(pages, verdict.band.edge)
        print(
            f"Folio band: {verdict.band.edge} of the page, "
            f"{verdict.band.lo:.3f}–{verdict.band.hi:.3f} of its height; "
            f"read {plural(verdict.geometric_count, 'further folio')} there, "
            f"{cut} of them taken out of the body",
            file=sys.stderr,
        )
    if restored:
        print(
            f"Folio candidates the consensus rejected, returned to the text: "
            f"{restored}",
            file=sys.stderr,
        )
    return verdict


def _place_headings(pages: list, contents_entries: list, outline_positional: list,
                    raw_by_pos: dict, toc_pages: list, heads, lifted: dict):
    """Stage 10: where the headings stand (Gliederungsmodell §5.2).

    Returns (sources, placement): the wants of contents and outline merged,
    and where they were placed (None where neither names a heading).

    After the verdict, because rules 2 and 3 read the labels it decided on,
    and after the folios have been restored and cut, because only then is the
    body what the reader will see. Before assign_modes, because what a page
    is headed is part of what a page is.
    """
    from scriptor.reflow import placement as placement_mod
    from scriptor.reflow.regions import region_of_heading
    from scriptor.structure import Entry, learn_schemes

    placement = None
    contents_wants: list = []
    if contents_entries:
        learnt = learn_schemes([
            Entry(text=e.text, page=e.page if e.page >= 0 else None,
                  region=region_of_heading(e.title))
            for e in contents_entries
        ])
        contents_wants = [
            placement_mod.Want(
                text=e.text, title=e.text, depth=depth,
                page=str(e.page) if e.page >= 0 else None, source="contents",
                region=region_of_heading(e.title))
            for e, depth in zip(contents_entries, learnt.depths)
        ]
    outline_wants = [
        placement_mod.Want(text=e.title, title=e.title, depth=e.level,
                           pos=e.page, source="outline",
                           region=region_of_heading(e.title))
        for e in outline_positional
    ]
    sources = placement_mod.merge(contents_wants, outline_wants)
    if sources.wants:
        placement = placement_mod.place(
            sources.wants, raw_by_pos,
            {p.index: (p.label, p.label_source) for p in pages},
            skip={p.index for p in toc_pages},
            # The openings whose title the outline lifted off the page, by
            # physical position (``headings_by_pos`` counts from 0).
            headed={k + 1: title for k, title in lifted.items()},
        )
        applied = placement_mod.apply(pages, placement, heads,
                                      skip={p.index for p in toc_pages})
        by_rule = Counter(p.rule for p in placement.placed)
        print(
            f"Headings placed: {len(placement.placed)} of "
            f"{plural(len(sources.wants), 'entry', 'entries')} "
            f"(on the page named {by_rule[2] + by_rule[3]}, by reading order "
            f"{by_rule[4]}); "
            + (f"{len(placement.standing)} already their page's heading, "
               if placement.standing else "")
            + f"{len(placement.unplaced)} found on no page, "
            f"{len(placement.rejected)} declined, {len(applied.lost)} gone "
            f"from the body",
            file=sys.stderr,
        )
        if sources.matched or outline_wants:
            print(
                f"Contents and outline: {sources.matched} of "
                f"{plural(len(outline_wants), 'outline entry', 'outline entries')} also named by "
                f"the contents — "
                + ("one list, the outline states the depths"
                   if sources.same_list else "two lists, both heard"),
                file=sys.stderr,
            )
        if applied.heads_kept or applied.heads_removed:
            print(
                f"Head-region lines carrying a known title: "
                f"{applied.heads_kept} confirmed as the heading, "
                f"{applied.heads_removed} removed as running heads",
                file=sys.stderr,
            )
    return sources, placement


def _regions_and_notes(pages: list, fn_blocks: list, page_headers: list, cleaned: list,
                       sources, placement):
    """Stage 11: modes, the front matter's small type, regions, the list
    treatment behind them (``assign_treatment``), endnotes, and the
    numbering judged. Returns the numbering verdict (None where no list or
    outline names a heading).

    The treatment comes after the regions, because it is the region's; the
    numbering after the regions, so that a contents page or a bibliography
    is not asked, and before the calibration, because a line that has become
    a heading is no longer a line of running text.
    """
    from scriptor.reflow import placement as placement_mod
    from scriptor.structure import is_roman_volume

    numbering = None
    assign_modes(pages)
    mode_counts = Counter(p.mode for p in pages)
    print(f"Mode distribution: {dict(mode_counts)}", file=sys.stderr)

    front_matter_notes_as_text(pages, fn_blocks)

    from scriptor.reflow.regions import assign_regions
    assign_regions(pages, page_headers=page_headers)
    treated = assign_treatment(pages)
    if treated:
        print(
            "List treatment, bounded by its region: "
            + ", ".join(f"{plural(n, 'page')} {mode}" for mode, n in sorted(treated.items())),
            file=sys.stderr,
        )
    named = Counter(p.region for p in pages if p.region and p.region != "main")
    print(
        f"Regions named: {dict(named) if named else 'none — the document reads as running text'}",
        file=sys.stderr,
    )

    # Endnotes (reflow/endnotes.py): the notes part read from its text as the
    # strippers left it -- parse_page took each of its pages for a page of
    # footnotes -- and each note hung on the page its marker stands on.
    from scriptor.reflow import endnotes as endnotes_mod
    from scriptor.reflow.regions import APPARATUS
    # Each run of notes pages on its own, annotating the text since the run
    # before it: a stray "Anmerkungen" on the contents' second page names one
    # page and holds no note.
    runs: list[list[int]] = []
    for pos, p in enumerate(pages):
        if p.region == "notes":
            if runs and runs[-1][-1] == pos - 1:
                runs[-1].append(pos)
            else:
                runs.append([pos])
    # And the parts that open in the middle of a page, under a contribution's
    # last paragraph (endnotes.inline_parts): in page order with the others,
    # each annotating the text since the part before it.
    taken = {pos for run in runs for pos in run}

    def lines_of(pos: int) -> list[str]:
        return endnotes_mod.page_lines(pages[pos], fn_blocks[pages[pos].index - 1])

    units: list[tuple[int, list[int], dict]] = (
        [(run[0], run, {}) for run in runs]
        + [(min(part), [], part) for part in endnotes_mod.inline_parts(pages, taken, lines_of)])
    units.sort(key=lambda u: u[0])
    since = 0
    for first, notes_at, inline in units:
        stream: list[tuple[int, str]] = []
        for pos in notes_at:
            p = pages[pos]
            # The folio stays with the text when the small type is cut off
            # below it (split_small_type_block), so it is taken off there,
            # before the block is set back under the text it was cut from.
            lines = (_without_folio(cleaned[p.index - 1].split("\n"), p)
                     + list(fn_blocks[p.index - 1] or []))
            stream += [(pos, ln) for ln in lines]
        if notes_at:
            # A part the regions named may run on past its pages.
            inline = endnotes_mod.run_on(
                pages, taken, lines_of, notes_at[-1], endnotes_mod.read_notes(stream))
        for pos, (start, end) in sorted(inline.items()):
            stream += [(pos, ln) for ln in lines_of(pos)[start:end]]
        part = endnotes_mod.read_notes(stream)
        endnotes_mod.lift_unnumbered(part)
        if part.collections:
            # The notes' shape counts towards the volume's form, on the page
            # the part opens on.
            pages[first].note_forms[endnotes_mod.SHAPE_KINDS[part.shape]] += sum(
                1 for c in part.collections for n in c.notes if n.number > 0)
            if notes_at:
                endnotes_mod.apply_skeleton(pages, notes_at, part)
            endnotes_mod.apply_inline(pages, inline, part, lines_of)
            last = max([*notes_at, *inline])
            # The text above a head on the part's first page is its own; what
            # follows the part's end on its last page is the next contribution's.
            upto = first if notes_at else first + 1
            since_next = last if inline.get(last, (0, None))[1] is not None else last + 1
            scope = [pos for pos in range(since, upto)
                     if pages[pos].mode == "main" and pages[pos].region not in APPARATUS]
            since = since_next
            bound = endnotes_mod.bind(pages, part, scope)
            print(
                f"Endnotes{'' if notes_at else ' (opening mid-page)'}: "
                f"{sum(r[1] for r in bound.rows)} in "
                f"{plural(len(bound.rows), 'collection')}, markers {bound.form}: "
                f"{bound.found} found, {bound.hanging} hanging, "
                f"{bound.unbound} left in the notes part",
                file=sys.stderr,
            )

    # The numbered lines no entry placed, judged against the volume's own
    # table of schemes (§5.4). After the regions, so that a contents page or a
    # bibliography is not asked; before the calibration, because a line that
    # has become a heading is no longer a line of running text.
    if sources.wants:
        roman = is_roman_volume(w.text for w in sources.wants)
        numbering = placement_mod.judge_numbering(
            pages, sources.table, roman=roman,
            leads=placement_mod.placed_schemes(placement, roman=roman))
        if numbering.refused or numbering.promoted:
            print(
                f"Numbered lines judged: {len(numbering.refused)} refused as "
                f"headings the contents does not name, {len(numbering.promoted)} "
                f"taken as the level below it",
                file=sys.stderr,
            )
    return numbering


def _note_order(pages: list, out_path: str) -> None:
    """Stage 11b: every footnote number read against the volume's count
    (reflow/noteorder.py). After the notes are read and the endnotes hung on
    their pages, before anything is placed or counted for the calibration.
    The changes are listed in ``<out>.noteorder.txt``."""
    from scriptor.reflow import noteorder

    order = noteorder.read_order(pages)
    noteorder.apply(pages, order)
    for line in noteorder.describe(pages, order):
        print(line, file=sys.stderr)
    op = Path(out_path)
    op.with_suffix(op.suffix + ".noteorder.txt").write_text(
        noteorder.details(pages, order), encoding="utf-8")


def _calibrate(pages: list, ocr_profile):
    """Stage 12: the paragraph threshold over the main pages, and the glyph
    evidence for the footnote digits. Returns (threshold, evidence)."""
    threshold, hist = calibrate_threshold(pages)
    print(f"Calibration (main pages only): threshold <= {threshold} chars", file=sys.stderr)
    print(f"  Most common line lengths: {hist.most_common(5)}", file=sys.stderr)

    # Counted once, used by both renders and by the decision applier. If the two
    # renders disagreed on the ranking, "cand 1" in the decision file would mean
    # one glyph while writing it and another while reading it back.
    evidence = document_evidence(pages, threshold, ocr_profile)
    known = {d for d, _g in evidence.counts} | {d for d, _g in evidence.pseudo}
    for digit in sorted(known):
        if not evidence.informed(digit):
            continue
        glyphs = sorted(
            evidence.glyphs_for(digit), key=lambda g: -evidence.share(digit, g)
        )
        shown = ", ".join(
            f"{g!r} {evidence.count(digit, g)}x ({evidence.share(digit, g):.0%})"
            for g in glyphs
        )
        source = " (profile)" if evidence.from_profile(digit) else ""
        print(f"Glyph evidence for footnote {digit}{source}: {shown}", file=sys.stderr)
    return threshold, evidence


def _render_and_write(pages: list, threshold: int, evidence, out_path: str, fmt: str,
                      decisions, chunking_strategy: str, verdict, sources, placement,
                      numbering):
    """Stage 13: the master and its annotated twin rendered, and every sidecar
    written beside them — notes, audit, pagination, structure, decisions."""
    from scriptor.reflow import decisions as decisions_mod
    from scriptor.reflow.regions import region_of_heading

    from scriptor.reflow.pagination.report import (
        profile_line,
        render_report as render_pagination_report,
        render_sidecar,
    )
    pagination = profile_line(pages, verdict)

    # The volume's division (§6.5). Built from the finished master, because the
    # sidecar lists the master's own '#' lines in their order -- that is the
    # join a consumer reads it by -- and from what the render knows and the
    # master cannot say: the true depth of a heading past the sixth level.
    # Computed once and held: both renders declare the same division.
    from scriptor.document import structure_of_master
    from scriptor.reflow.regions import FORMAT_VERSION
    from scriptor.structure import Witness, describe as describe_structure
    from scriptor.reflow.outline import fold

    witnesses: dict[str, Witness] = {}
    for p in (placement.placed if placement else ()):
        witnesses.setdefault(
            fold(p.want.title),
            Witness(p.want.source, f"placed by rule {p.rule}"))
    for row in (numbering.promoted if numbering else ()):
        witnesses.setdefault(
            fold(row["text"]),
            Witness("numbering", "a form the volume's table does not know"))
    held: dict = {}

    def structure_line(body: str, depths: list[tuple[int, str]]) -> str:
        if "structure" not in held:
            held["structure"] = structure_of_master(
                body, depths, sources.table, format_version=FORMAT_VERSION,
                region_of=region_of_heading,
                witness_of=lambda node: heading_witness(witnesses, node),
                unplaced=[{"text": w.text, "page": w.page}
                          for w in (placement.unplaced if placement else ())],
                rejected=[{"text": w.text, "page": w.page, "reason": why}
                          for w, why in (placement.rejected if placement else ())]
                + list(numbering.refused if numbering else ()),
            )
            # A volume that prints no heading declares no division: the line
            # would say "0 headings" and the sidecar would carry a bare version.
            held["line"] = (describe_structure(held["structure"])
                            if held["structure"].headings else None)
        return held["line"]

    decisions.reset_report()
    note_records: list = []
    clean_output, _ = render_book(
        pages, threshold, fmt, decisions=decisions, evidence=evidence,
        chunking_strategy=chunking_strategy, pagination=pagination,
        structure=structure_line, notes=note_records,
    )
    Path(out_path).write_text(clean_output, encoding="utf-8")
    print(f"Written: {out_path}", file=sys.stderr)
    if fmt == "md" and note_records:
        import json
        notes_path = Path(out_path).with_name(Path(out_path).name + ".notes.json")
        notes_path.write_text(
            json.dumps(notes_sidecar(note_records, pages), ensure_ascii=False, indent=1),
            encoding="utf-8")
        print(f"Notes: {plural(len(note_records), 'footnote')} -> {notes_path}",
              file=sys.stderr)

    if decisions.accepted:
        print(
            f"Decisions: {plural(len(decisions.applied), 'marker')} placed",
            file=sys.stderr,
        )
    for page, fn in decisions.unmatched:
        print(
            f"  ! decision for footnote {fn} on page {page} matched no candidate "
            f"and was ignored",
            file=sys.stderr,
        )
    if decisions.witnessed:
        print(
            f"Page image: {plural(len(decisions.witnessed), 'marker')} placed "
            f"where the image reads the number",
            file=sys.stderr,
        )

    # The proof (always, option 3): the master with its flags, a second render
    # pass with the annotator. Until format 0.8.0 it was book.review.md.
    from scriptor.reflow.confidence import Annotator
    annotator = Annotator()
    decisions.reset_report()   # the clean render already reported; do not double count
    proof_output, _ = render_book(
        pages, threshold, fmt, annotator=annotator, decisions=decisions,
        evidence=evidence, chunking_strategy=chunking_strategy,
        pagination=pagination, structure=structure_line,
    )
    op = Path(out_path)
    proof_path = op.with_name(f"{op.stem}.proof{op.suffix}")
    proof_path.write_text(proof_output, encoding="utf-8")
    print(
        f"Proof: {proof_path}  "
        f"({plural(len(annotator.annotations), 'uncertain footnote')})",
        file=sys.stderr,
    )

    # Extended audit sidecar built from the annotations + run summary.
    from scriptor.reflow.confidence import render_audit
    total_fn_defs = sum(len(p.footnotes) for p in pages)
    audit_text = render_audit(
        annotator.annotations, total_fn_defs, len(pages), out_path
    )
    audit_path = op.with_suffix(op.suffix + ".audit.txt")
    audit_path.write_text(audit_text, encoding="utf-8")
    print(
        f"Audit: {plural(len(annotator.annotations), 'uncertain footnote')} -> {audit_path}",
        file=sys.stderr,
    )

    # Pagination sidecars: the machine channel for archilles, and the report a
    # reader checks the verdict with. Both are written from the same verdict, so
    # they can never disagree with each other or with the master.
    pagination_json = op.with_suffix(op.suffix + ".pagination.json")
    pagination_json.write_text(render_sidecar(pages, verdict), encoding="utf-8")
    pagination_txt = op.with_suffix(op.suffix + ".pagination.txt")
    pagination_txt.write_text(
        render_pagination_report(pages, verdict, out_path), encoding="utf-8"
    )
    print(
        f"Pagination: {pagination}; "
        f"{plural(len(verdict.rejected), 'reading')} overruled -> {pagination_txt}",
        file=sys.stderr,
    )

    # Structure sidecars, the same two channels: the machine one for archilles,
    # where the depth past the sixth level and the chapter level live, and the
    # tree a reader checks them against. Both from the same Structure.
    structure = held.get("structure")
    if structure is not None and structure.headings:
        from scriptor.structure import render_structure_sidecar
        structure_json, structure_report = render_structure_sidecar(
            structure, Path(out_path).name)
        op.with_suffix(op.suffix + ".structure.json").write_text(
            structure_json, encoding="utf-8")
        structure_txt = op.with_suffix(op.suffix + ".structure.txt")
        structure_txt.write_text(structure_report, encoding="utf-8")
        print(f"Structure: {held['line']} -> {structure_txt}", file=sys.stderr)

    # Decision sidecar: the still-open choices, ready to be marked. Regenerated
    # every run, so it shrinks as decisions are made and applied.
    decisions_out = op.with_name(op.name + ".decisions.txt")
    decisions_out.write_text(
        decisions_mod.render_template(
            annotator.annotations, out_path, str(decisions_out)
        ),
        encoding="utf-8",
    )
    open_count = sum(len(a.candidates) for a in annotator.annotations if a.page)
    print(
        f"Decisions open: {plural(open_count, 'candidate')} -> {decisions_out}",
        file=sys.stderr,
    )
    return annotator.open_notes()


def _main(
    src_dir: str,
    out_path: str,
    fmt: str | None = None,
    decisions_path: str | None = None,
    profile_path: str | None = None,
    chunking_strategy: str = "scientific",
) -> list[tuple[int, int, str]]:
    """The stages of a reflow, in the order they must run. Each stage's
    docstring says what it needs from the ones before it."""
    decisions, ocr_profile = _load_settings(decisions_path, profile_path)
    src, page_models, fmt, gutter, reconstructions = _read_lines(src_dir, out_path, fmt)
    doc_body_size, splits, fn_blocks, page_lines = _cut_note_blocks(reconstructions)
    page_lines, fn_blocks = _resolve_characters(page_lines, fn_blocks)
    columns = _line_structure(page_lines, splits, reconstructions, doc_body_size, gutter)
    (page_lines, headings_by_pos, chapter_starts, chapter_titles,
     outline_positional) = _confirm_outline(columns, src, page_models)
    rescued, lists, known, heads = _known_titles(
        page_lines, headings_by_pos, outline_positional)
    (raw_texts, search_texts, cleaned, fn_blocks, headers,
     rescued_by_ordinal) = _strip_running_elements(
        page_lines, chapter_titles, fn_blocks, rescued, heads, lists, known)
    pages, page_headers = _parse_pages(
        cleaned, raw_texts, fn_blocks, page_models, reconstructions, heads,
        rescued_by_ordinal, headers, headings_by_pos)
    (chapter_starts, contents_entries, toc_pages, raw_by_pos, edges,
     links) = _chapters_and_links(pages, chapter_starts, raw_texts, search_texts,
                                  page_models)
    verdict = _verdict(pages, chapter_starts, edges, rescued_by_ordinal, links)
    sources, placement = _place_headings(
        pages, contents_entries, outline_positional, raw_by_pos, toc_pages, heads,
        headings_by_pos)
    numbering = _regions_and_notes(
        pages, fn_blocks, page_headers, cleaned, sources, placement)
    _note_order(pages, out_path)
    threshold, evidence = _calibrate(pages, ocr_profile)
    evidence.witness = image_witness(src, pages)
    return _render_and_write(pages, threshold, evidence, out_path, fmt, decisions,
                             chunking_strategy, verdict, sources, placement, numbering)


if __name__ == "__main__":
    args = sys.argv[1:]
    fmt = None
    if "--format" in args:
        i = args.index("--format")
        fmt = args[i + 1]
        del args[i : i + 2]
    if len(args) >= 2:
        main(args[0], args[1], fmt)
    else:
        main(".", "Staufer_und_Welfen_reflow.txt", fmt)
