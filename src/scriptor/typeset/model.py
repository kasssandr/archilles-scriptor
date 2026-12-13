"""A prepared document as the typesetter reads it: blocks and runs, no markup.

The typesetter never writes Typst markup. Typst reads ``#``, ``$``, ``@``,
``<``, ``*``, ``_`` and a line opening with ``=``, ``-`` or ``+`` as syntax, so
a master turned into markup would need escaping as fragile as LaTeX's ("3.
Literatur" would become a list). Instead the master is read here into plain
data -- blocks, and runs of text with their emphasis and script -- and the
template builds the document from that. Nothing in a run is ever interpreted
by Typst.

What a block is follows the format (PREPARED_FORMAT_SPEC):

- a page marker on a line of its own is a page (§4.2, 0.7.0); one opening a
  block, or standing inside a paragraph, is a page too, and a paragraph it
  stands in is cut there into two parts, the second continuing the first;
- in a document written before 0.7.0 a heading directly in front of a block
  that opens with a marker belongs to that marker's page (§4.2), so the page
  moves in front of the heading;
- where a pagination sidecar exists, a marker whose label it does not know is
  book text that looks like one ("[p. 73, ed. Buber]") and stays text;
- a footnote anchor carries the note's id; the number printed beside it comes
  from the notes sidecar (§6.6), and where there is none it is the id itself,
  with 0 printed as an asterisk (a title note);
- an image on a line of its own (``![alt](file)``, or Obsidian's
  ``![[file]]``) is an image, found beside the master or in an
  ``attachments`` folder beside it or above it. One standing before the
  first page marker is the source's unnumbered first page, its title page:
  it is set as that page, and the title page transcribed -- usually
  following the image, which stands first -- becomes its description.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote

from scriptor import notestyle
from scriptor.typeset import enrichments as enr
from scriptor.document import DEF_RE, load_bundle, parse_prepared
from scriptor.reflow.regions import read_metadata_block

_MARKER = r"\[p\. (?P<label>[^\]\n]+)\](?:\{#[^}\n]*\})?"
MARKER_ONLY_RE = re.compile(rf"^{_MARKER}$")
OPENING_MARKER_RE = re.compile(rf"^{_MARKER}[ \t]+")
HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
TABLE_LINE_RE = re.compile(r"^[ \t]*\|.*\|[ \t]*$")
TABLE_RULE_RE = re.compile(r"^[ \t]*\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*$")
ITEM_RE = re.compile(r"^([ \t]*)[-*+][ \t]+(.*)$")
# A section break (spec §4.10): three asterisks or more on a line of their own,
# Markdown's thematic break; dashes and underscores are read the same way.
SECTION_RE = re.compile(r"^[ \t]*(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
# How the original marks it (the field ``section_break``), and what is set for
# it: a blank line sets nothing but the space -- at the head of a page, where
# a blank would not show, the asterisks.
SECTION_MARKS = {"blank": "", "asterisks": "*\u2003*\u2003*", "asterism": "\u2042",
                 "tildes": "~\u2003~\u2003~", "dots": "\u00b7\u2003\u00b7\u2003\u00b7"}
QUOTE_RE = re.compile(r"^>[ \t]?(.*)$")
# Regions whose paragraphs are entries: set with a hanging indent, so that the
# word an entry is found by (an author, a keyword) stands out at the left.
ENTRY_REGIONS = ("bibliography", "index", "abbreviations")

IMAGE_RE = re.compile(
    r"^!\[\[(?P<wiki>[^\]|\n]+)(?:\|[^\]\n]*)?\]\]$"
    r"|^!\[(?P<alt>[^\]\n]*)\]\((?P<path><[^>\n]+>|[^)\s]+)(?:[ \t]+\"[^\"\n]*\")?\)$"
)
BLOCK_RE = re.compile(r"[^\n]*\S[^\n]*(?:\n[^\n]*\S[^\n]*)*")

# One pass over everything inline that is not plain text. The order is the
# order of precedence: an escape first, so that "\*" is never emphasis.
INLINE_RE = re.compile(
    r"(?P<esc>\\[\\`*_{}\[\]()#+\-.!|<>~^&])"
    rf"|(?P<page>{_MARKER})"
    r"|(?P<note>\[\^(?P<id>\d+)\])"
    r"|(?P<flag>\[\?\??FN:[^\]]*\])"
    r"|(?P<cit>\[(?P<cittext>[^\]]+)\]\{\.cit[^}]*\})"
    r"|(?P<link>\[(?P<linktext>[^\]]+)\]\((?:[^()\s]|\([^)]*\))*\))"
    r"|(?P<tag></?dnt>|<a\s[^>]*>\s*</a>|<br\s*/?>)"
    r"|(?P<strong>\*\*)"
    r"|(?P<em>[*_])"
)

# Scripts that need a language of their own: for the font, and so that the
# hyphenation of the surrounding language does not touch them.
_SCRIPTS = (
    ("el", re.compile(r"[Ͱ-Ͽἀ-῿]")),
    ("he", re.compile(r"[֐-׿יִ-ﭏ]")),
)
_SCRIPT_RUN_RE = re.compile(
    r"[Ͱ-Ͽἀ-῿](?:[Ͱ-Ͽἀ-῿̀-ͯ\s'’·,.;:]*"
    r"[Ͱ-Ͽἀ-῿̀-ͯ])?"
    r"|[֐-׿יִ-ﭏ](?:[֐-׿יִ-ﭏ\s'״׳,.;:־]*"
    r"[֐-׿יִ-ﭏ])?"
)


class _Inline:
    """Turns one stretch of Markdown into runs, keeping emphasis across calls
    so that a paragraph cut at a page marker keeps its italics running."""

    def __init__(self, known_labels: set[str] | None, pages: bool = True,
                 lettered: dict | None = None, labels: tuple[str, ...] = (),
                 strip: bool = False) -> None:
        self.known = known_labels
        self.pages = pages
        self.italic = False
        self.bold = False
        # Enrichments (typeset.enrichments): where a dict is given, each becomes
        # a note of its own series, kept here under "x1", "x2" …; with
        # ``strip`` they are left out; else they stay in the text as the
        # master has them. ``labels`` are the ones the document declares.
        self.lettered = lettered
        self.labels = labels
        self.strip = strip

    def runs(self, text: str) -> list[dict]:
        if self.lettered is None and not self.strip:
            return self._runs(text)
        out: list[dict] = []
        pos = 0
        for f in enr.find(text, self.labels):
            # One that is all there is (a line a later edition adds to a
            # list) is a block of its own, not a remark on a place.
            whole = not text[:f.start].strip() and not text[f.end:].strip(" .")
            if self.strip and whole:
                return []
            if not self.strip and (whole or enr.short(
                    text[pos:f.start], text[f.content:f.end - 1], f.translation)):
                continue
            out.extend(self._runs(text[pos:f.start]))
            if out and out[-1]["t"] == "text":
                out[-1]["s"] = out[-1]["s"].rstrip()
                if not out[-1]["s"]:
                    out.pop()
            pos = f.end
            if self.strip:
                if not out:
                    while pos < len(text) and text[pos] in " \t":
                        pos += 1
                continue
            nid = f"x{len(self.lettered) + 1}"
            inner = _Inline(self.known, pages=False)
            # A corrigendum keeps its label in the note: "1912: Dezember"
            # says what "Dezember" alone would not.
            body = text[f.content if f.translation else f.start + 1:f.end - 1]
            self.lettered[nid] = _trim(inner.runs(body))
            out.append({"t": "note", "id": nid})
        out.extend(self._runs(text[pos:]))
        return out

    def _text(self, out: list[dict], s: str) -> None:
        if not s:
            return
        pos = 0
        for m in _SCRIPT_RUN_RE.finditer(s):
            self._plain(out, s[pos:m.start()], None)
            lang = next(code for code, rx in _SCRIPTS if rx.match(m.group(0)))
            self._plain(out, m.group(0), lang)
            pos = m.end()
        self._plain(out, s[pos:], None)

    def _plain(self, out: list[dict], s: str, lang: str | None) -> None:
        if not s:
            return
        run = {"t": "text", "s": s}
        if self.italic:
            run["i"] = True
        if self.bold:
            run["b"] = True
        if lang:
            run["lang"] = lang
        last = out[-1] if out else None
        if last and last["t"] == "text" and {k: v for k, v in last.items() if k != "s"} == \
                {k: v for k, v in run.items() if k != "s"}:
            last["s"] += s
        else:
            out.append(run)

    def _runs(self, text: str) -> list[dict]:
        out: list[dict] = []
        pos = 0
        for m in INLINE_RE.finditer(text):
            self._text(out, text[pos:m.start()])
            pos = m.end()
            kind = m.lastgroup
            if kind == "esc":
                self._text(out, m.group(0)[1])
            elif kind == "page":
                label = m.group("label")
                if self.pages and (self.known is None or label in self.known):
                    out.append({"t": "page", "label": label})
                else:
                    self._text(out, m.group(0))
            elif kind == "note":
                # The master stands an anchor as a word of its own (spec §4.3,
                # spacing); set, the number sits close to what it annotates.
                if out and out[-1]["t"] == "text":
                    out[-1]["s"] = out[-1]["s"].rstrip()
                    if not out[-1]["s"]:
                        out.pop()
                out.append({"t": "note", "id": int(m.group("id"))})
            elif kind in ("flag", "tag"):
                continue
            elif kind == "cit":
                out.extend(self.runs(m.group("cittext")))
            elif kind == "link":
                out.extend(self.runs(m.group("linktext")))
            elif kind == "strong":
                self.bold = not self.bold
            elif kind == "em":
                ch = m.group(0)
                before = text[m.start() - 1] if m.start() else " "
                after = text[m.end()] if m.end() < len(text) else " "
                # An underscore between two letters is a letter's, not emphasis
                # (Pandoc's intraword rule); an asterisk always counts.
                if ch == "_" and before.isalnum() and after.isalnum():
                    self._text(out, ch)
                else:
                    self.italic = not self.italic
        self._text(out, text[pos:])
        return out


def language(body: str, metadata: dict[str, str]) -> str:
    """The language the hyphenation follows: what the text itself speaks first.

    A translation keeps the front matter of its source, ``language: en``
    included, and German set with English patterns breaks wrongly.
    """
    from scriptor.reflow.translation import word_language

    spoken = word_language(body[:200_000])
    if spoken:
        return spoken
    return (metadata.get("language") or "de").split("-")[0].lower()


def _authors(text: str, metadata: dict[str, str]) -> list[str]:
    """``author:`` as a value or as a YAML list of ``- "[[Name]]"`` lines."""
    if metadata.get("author"):
        values = [metadata["author"]]
    else:
        block = re.match(r"\A---\r?\n(.*?)\r?\n---", text, re.S)
        lines = block.group(1).splitlines() if block else []
        values, inside = [], False
        for line in lines:
            if re.match(r"^author:\s*$", line):
                inside = True
            elif inside and (m := re.match(r"^\s+-\s+(.*)$", line)):
                values.append(m.group(1))
            elif inside:
                break
    return [re.sub(r"[\[\]\"']", "", v).strip() for v in values if v.strip()]


def _notes_sidecar(master: Path) -> dict[int, dict]:
    """The notes sidecar (spec §6.6) by id: printed number, and for an
    endnote the page its text is printed on and the head it is set under."""
    sidecar = master.with_name(master.name + ".notes.json")
    if not sidecar.exists():
        return {}
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    out = {}
    for n in payload.get("notes", []):
        on = n.get("printed_on") or {}
        out[int(n["id"])] = {
            "number": None if n.get("number") is None else str(n["number"]),
            "printed_on": on.get("label"),
            "collection": n.get("collection"),
        }
    return out


def _region_at(marks: list[tuple[str, int]], offset: int) -> str:
    region = "main"
    for name, at in marks:
        if at > offset:
            break
        region = name
    return region


def _paragraph(inline: _Inline, lines: list[str], keep_lines: bool) -> list[dict]:
    """A paragraph as blocks: cut at every page marker inside it."""
    runs: list[dict] = []
    for i, line in enumerate(lines):
        if i:
            # A line ending in two blanks or a backslash breaks there (Pandoc's
            # hard line break: verse).
            hard = keep_lines or re.search(r"(?:  |\\)$", lines[i - 1].rstrip("\r\n"))
            runs.append({"t": "br"} if hard else {"t": "text", "s": " "})
        runs.extend(inline.runs(re.sub(r"\\$", "", line.strip())))
    _pull_before_pages(runs)
    blocks: list[dict] = []
    current: list[dict] = []
    cont = False
    for run in runs:
        if run["t"] == "page":
            if _has_text(current):
                blocks.append({"t": "para", "runs": _trim(current), "cont": cont})
                cont = True
            blocks.append({"t": "page", "label": run["label"]})
            current = []
        else:
            current.append(run)
    if _has_text(current):
        blocks.append({"t": "para", "runs": _trim(current), "cont": cont})
    return blocks


# What may not open a page: the punctuation that closes the word before a
# page marker, glued to the marker ("supporters [p. 251]. Some"), and a dash
# between blanks (" – "), which goes with the words before it.
_CLOSING = re.compile(r"[.,;:!?…)\]»›“”’'\"]+")
_DASH = re.compile(r"\s+[–—](?=\s|$)")


def _pull_before_pages(runs: list[dict]) -> None:
    """Move, in place, what may not open a page from behind each page marker
    to the end of the text before it: a word broken over the leaf stands
    whole on the page it began on, and so does what closes it."""
    for i in range(1, len(runs) - 1):
        page, nxt = runs[i], runs[i + 1]
        if page["t"] != "page" or nxt["t"] != "text":
            continue
        prev = next((r for r in reversed(runs[:i]) if r["t"] != "page"), None)
        if prev is None or prev["t"] != "text" or not prev["s"].strip():
            continue
        m = _CLOSING.match(nxt["s"]) or _DASH.match(nxt["s"])
        if not m:
            continue
        moved = m.group(0)
        prev["s"] = prev["s"].rstrip() + (" " + moved.strip() if moved[0].isspace() else moved) + " "
        nxt["s"] = nxt["s"][m.end():].lstrip()


def _section_form(value: str | None) -> str:
    """The form of the original's section breaks (``SECTION_MARKS``), its
    first word; asterisks where it is not given or not known."""
    word = (value or "").split()[0].lower() if (value or "").split() else ""
    return word if word in SECTION_MARKS else "asterisks"


def _has_text(runs: list[dict]) -> bool:
    return any(r["t"] == "note" or (r["t"] == "text" and r["s"].strip()) for r in runs)


def _trim(runs: list[dict]) -> list[dict]:
    """Runs without the blanks a cut leaves at either end."""
    runs = [dict(r) for r in runs]
    while runs and runs[0]["t"] == "br":
        runs.pop(0)
    while runs and runs[-1]["t"] == "br":
        runs.pop()
    if runs and runs[0]["t"] == "text":
        runs[0]["s"] = runs[0]["s"].lstrip()
    if runs and runs[-1]["t"] == "text":
        runs[-1]["s"] = runs[-1]["s"].rstrip()
    return [r for r in runs if r["t"] != "text" or r["s"]]


def _cells(line: str) -> list[str]:
    inner = line.strip()[1:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", inner)]


def _block(inline: _Inline, text: str, region: str) -> list[dict]:
    lines = text.split("\n")
    first = lines[0].strip()
    if m := MARKER_ONLY_RE.match(first):
        # The pagination knows the pages the reading found; the front matter
        # is where a reader adds the ones it did not (a blank page, the
        # flaps), and a marker standing alone on its line there is one.
        if len(lines) == 1 and (inline.known is None or m.group("label") in inline.known
                                or region == "front-matter"):
            return [{"t": "page", "label": m.group("label")}]
    if region == "front-matter" and len(lines) > 1 and any(HEADING_RE.match(ln) for ln in lines):
        # A title page set line under line: each heading a block of its own,
        # the lines between them a paragraph.
        out: list[dict] = []
        run: list[str] = []
        for ln in lines + ["# "]:
            if HEADING_RE.match(ln):
                if run:
                    out += _block(inline, "\n".join(run), region)
                    run = []
                if ln.strip("# \t"):
                    out += _block(inline, ln, region)
            else:
                run.append(ln)
        return out
    if len(lines) == 1 and SECTION_RE.match(first):
        return [{"t": "section"}]
    if len(lines) == 1 and (m := IMAGE_RE.match(first)):
        name = m.group("wiki") or m.group("path").strip("<>")
        return [{"t": "image", "name": unquote(name.strip()), "alt": (m.group("alt") or "").strip()}]
    if len(lines) == 1 and (m := HEADING_RE.match(first)):
        return [{"t": "heading", "depth": len(m.group(1)), "runs": _trim(inline.runs(m.group(2)))}]
    if all(TABLE_LINE_RE.match(ln) for ln in lines):
        rows = [_cells(ln) for ln in lines if not TABLE_RULE_RE.match(ln)]
        # The rows above the rule are the table's head (a pipe table has one).
        head = next((i for i, ln in enumerate(lines) if TABLE_RULE_RE.match(ln)), 0)
        cols = max(len(r) for r in rows)
        cells = [[_trim(inline.runs(c)) for c in r + [""] * (cols - len(r))] for r in rows]
        return [{"t": "table", "cols": cols, "head": head, "rows": cells,
                 "columns": [_plain(c) for c in cells[0]] if head else [],
                 "notes": any(r["t"] == "note" for row in cells for c in row for r in c)}]
    if ITEM_RE.match(lines[0]):
        items: list[tuple[int, list[str]]] = []
        for ln in lines:
            if m := ITEM_RE.match(ln):
                indent = len(m.group(1).replace("\t", "    "))
                items.append((indent, [m.group(2)]))
            elif items:
                items[-1][1].append(ln)
        unit = min((i for i, _ in items if i), default=2)
        out = []
        for indent, item_lines in items:
            for b in _paragraph(inline, item_lines, keep_lines=False):
                if b["t"] == "para":
                    b = {"t": "item", "level": indent // max(unit, 1), "runs": b["runs"]}
                out.append(b)
        return out
    if all(QUOTE_RE.match(ln) for ln in lines):
        return _quote(inline, [QUOTE_RE.match(ln).group(1) for ln in lines])
    return _paragraph(inline, lines, keep_lines=region == "front-matter")


def _quote(inline: _Inline, lines: list[str]) -> list[dict]:
    """A block quote. A quote of several `>` lines is verse: its lines stay
    lines, an empty `>` line parts the stanzas, and a nested `>>` line is the
    attribution, set flush right under the lines above it. A quote of one line is
    prose and fills its lines like a paragraph."""
    if len(lines) == 1:
        return [{**b, "t": "quote"} if b["t"] == "para" else b for b in _paragraph(inline, lines, False)]
    out: list[dict] = []
    gap = first = True
    for ln in lines:
        if src := QUOTE_RE.match(ln):
            out.append({"t": "attribution", "runs": _trim(inline.runs(src.group(1).strip()))})
        elif not ln.strip():
            gap = True
        else:
            for b in _paragraph(inline, [ln], False):
                if b["t"] == "para":
                    b = {"t": "quote", "verse": True, "runs": b["runs"],
                         "gap": "stanza" if gap and not first else ("first" if first else "")}
                    gap = first = False
                out.append(b)
    last = next((b for b in reversed(out) if b["t"] in ("quote", "attribution")), None)
    if last:
        last["end"] = True
    return out


def _pull_pages_before_headings(blocks: list[dict]) -> list[dict]:
    """Spec §4.2, documents before 0.7.0: a heading directly in front of a
    block that opens with a marker stands on that marker's page."""
    out: list[dict] = []
    for b in blocks:
        if b["t"] == "page" and b.get("opening"):
            k = len(out)
            while k and out[k - 1]["t"] == "heading":
                k -= 1
            if k < len(out):
                out.insert(k, b)
                continue
        out.append(b)
    for b in out:
        b.pop("opening", None)
    return out


def _plain(runs: list[dict]) -> str:
    return "".join(r["s"] for r in runs if r["t"] == "text").strip()


# A running head holds one line: a longer title gives its main title (before
# a colon or a full stop), and what is still too long is cut at a word.
HEAD_MAX = 60


def running_head(title: str) -> str:
    """The short form of ``title`` a running head carries. A bracket at its
    end without a figure in it is a note on the file ("(with translations)",
    "(de)"), not part of the title; one with figures ("(1150–1250)") is."""
    s = " ".join(title.split())
    s = re.sub(r"\s*\([^()\d]*\)$", "", s) or s
    if len(s) > HEAD_MAX:
        main = re.split(r"(?<=\w)[:.] ", s, maxsplit=1)[0]
        if len(main) >= 8:
            s = main
    if len(s) > HEAD_MAX:
        cut = s[:HEAD_MAX].rsplit(" ", 1)[0].rstrip(",;:–— ")
        s = cut + " …"
    return s


def _key(s: str | None) -> str:
    return re.sub(r"\W+", " ", (s or "").casefold()).strip()


_CONTENTS_HEADS = {"inhalt", "inhaltsverzeichnis", "contents", "table of contents",
                   "table des matières", "sommaire", "indice", "índice", "inhoud"}
_NOTES_HEAD = {"de": "Anmerkungen", "fr": "Notes", "it": "Note", "es": "Notas"}


def _front_matter(blocks: list[dict], title: str,
                  author: str = "") -> tuple[list[dict], list[list[dict]]]:
    """What stands before the first page marker, made into book front matter.

    The title page and its verso are set from the metadata, so a heading
    repeating the title goes, and so does a line under it naming only the
    author; the text of a ``front-matter`` region (the
    source's title page and imprint) moves to the verso. A table of contents
    is replaced by one set from the headings, with this setting's pages and
    links. Every other section of the front matter starts a page of its own.
    Returns the blocks and the imprint paragraphs.
    """
    first = next((i for i, b in enumerate(blocks) if b["t"] == "page"), None)
    if first is None:
        # Without pages there is no telling front matter from text.
        return [{"t": "body", "front": False}] + blocks, []
    front, rest = blocks[:first], blocks[first:]
    imprint = [b["runs"] for b in front if b.get("region") == "front-matter" and "runs" in b
               and b["t"] != "heading"]
    front = [b for b in front if b.get("region") != "front-matter"]
    titled: list[dict] = []
    image = next((b for b in front if b["t"] == "image" and b.get("path")), None)
    if image:
        # The source's title page, as an image: it is the first page, and the
        # title page transcribed describes it -- what stands in front of the
        # image, and after it the title and the paragraphs up to the first
        # block of another kind (the image first is the usual order). What
        # follows then before the first marker is front matter as usual.
        k = front.index(image)
        end = next((j for j in range(k + 1, len(front))
                    if front[j]["t"] != "para" and not (
                        front[j]["t"] == "heading"
                        and _key(_plain(front[j]["runs"])) == _key(title))), len(front))
        words = "\n".join(_plain(b["runs"]) for b in front[:k] + front[k + 1:end] if b.get("runs"))
        titled = [dict(image, t="titleimage", alt=image["alt"] or words or title)]
        front = front[end:]
    if front and front[0]["t"] == "heading" and _key(_plain(front[0]["runs"])) == _key(title):
        front = front[1:]
        # The author's name under the title: the title page names them.
        names = {_key(author)} | {_key(a) for a in author.split(",")} - {""}
        if front and front[0]["t"] == "para" and _key(_plain(front[0]["runs"])) in names:
            front = front[1:]
    out: list[dict] = []
    skipping = False
    for b in front:
        if b["t"] == "heading":
            skipping = False
            if b.get("region") == "contents" or _key(_plain(b["runs"])) in _CONTENTS_HEADS:
                out.append({"t": "toc", "runs": b["runs"]})
                skipping = True
                continue
            if out:
                out.append({"t": "break"})
        elif b.get("region") == "contents":
            if not any(x["t"] == "toc" for x in out):
                out.append({"t": "toc", "runs": []})
            skipping = True
        if not skipping:
            out.append(b)
    # What opens the front matter without a head of its own -- an author
    # line, a dedication -- is a page of its own, set in the middle.
    k = next((i for i, b in enumerate(out) if b["t"] != "para"), len(out))
    if k:
        out = [{"t": "dedication", "paras": [b["runs"] for b in out[:k]]}] + out[k:]
    # The text begins on a right-hand page of its own -- or, after a title
    # image with nothing else in front, on its verso, as in the source; its
    # first page marker needs no break of its own.
    if rest:
        rest[0] = dict(rest[0], first=True)
    if titled:
        # The next page of the source stands on the title's verso only where
        # it is a verso page itself (II, 2); otherwise the title gets a verso
        # of its own, and what follows begins recto.
        number = _label_number(rest[0]["label"]) if rest else None
        titled[0]["own_verso"] = bool(out) or number is None or number % 2 == 1
    return titled + out + [{"t": "body", "front": bool(out)}] + rest, imprint


# A page of the front matter this short, without a heading, is set in the
# middle of its page, as a dedication or a motto is.
SHORT_PAGE_CHARS = 300


def _source_front(blocks: list[dict]) -> tuple[list[dict], list[dict]]:
    """The source's own front matter, page by page, where the master gives it
    with its pages: a ``front-matter`` region holding page markers.

    Each page that carries anything becomes a page of the setting; a blank
    page of the source goes. The page keeps its side, so the setting keeps the
    book's order of recto and verso: a page the source numbers odd (i, iii, 5)
    stands on the right. Where the source's title page is among them -- the
    first page with a heading -- it replaces the title page the setting would
    make from the metadata, and its verso is where the imprint stands, this
    setting's note of provenance at its foot.

    A ``front-matter`` region without page markers -- the cover sheet of a
    journal article -- is left alone: it is the imprint (``_front_matter``).
    Returns the blocks without the region and the pages.
    """
    if not any(b["t"] == "page" and b.get("fm") for b in blocks):
        return blocks, []
    rest: list[dict] = []
    pages: list[dict] = []
    current: dict | None = None
    for b in blocks:
        if b["t"] == "page" and b.get("fm"):
            current = {"label": b["label"], "blocks": []}
            pages.append(current)
        elif b.get("region") == "front-matter":
            if current is None:
                current = {"label": None, "blocks": []}
                pages.append(current)
            current["blocks"].append(b)
        else:
            rest.append(b)
    out: list[dict] = []
    title_at: int | None = None
    for p in pages:
        content = [b for b in p["blocks"] if b["t"] != "para" or _plain(b["runs"])]
        if not content:
            continue
        number = _label_number(p["label"]) if p["label"] else None
        page = {"label": p["label"], "side": None if number is None else ("recto" if number % 2 else "verso"),
                "blocks": content}
        prose = sum(len(_plain(b["runs"])) for b in content if b["t"] == "para")
        if title_at is None and any(b["t"] == "heading" for b in content) and prose <= SHORT_PAGE_CHARS:
            # A title page names the book and little else; a flap with a
            # heading over its blurb is not one.
            page["kind"] = "title"
            title_at = len(out)
        elif (title_at is not None and len(out) == title_at + 1 and page["side"] != "recto"
              and number is not None and out[title_at]["side"] == "recto"
              and number == _label_number(out[title_at]["label"]) + 1):
            page["kind"] = "imprint"
        elif all(b["t"] == "para" for b in content) and prose <= SHORT_PAGE_CHARS:
            page["kind"] = "short"
        else:
            page["kind"] = "page"
        out.append(page)
    return rest, out


def _label_number(label: str) -> int | None:
    """The number a page label counts: "12" -> 12, "ii" or "II" -> 2."""
    if label.isdigit():
        return int(label)
    if not re.fullmatch(r"[ivxlcdm]+|[IVXLCDM]+", label):
        return None
    values = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    digits = [values[c] for c in label.lower()]
    return sum(-d if k + 1 < len(digits) and d < digits[k + 1] else d
               for k, d in enumerate(digits))


def find_image(name: str, master: Path) -> Path | None:
    """The file an image names: beside the master, or in an ``attachments``
    folder beside it or in a folder above it, where an Obsidian vault keeps
    what was pasted into it."""
    rel = Path(name)
    if rel.is_absolute():
        return rel if rel.is_file() else None
    folder = master.resolve().parent
    candidates = [folder / rel] + [f / "attachments" / rel for f in (folder, *folder.parents)]
    return next((c for c in candidates if c.is_file()), None)


def _place_images(blocks: list[dict], master: Path) -> list[str]:
    """Find the file of every image; mark an image that is all its page holds.
    Returns the names not found: those images are left out."""
    missing = []
    for i, b in enumerate(blocks):
        if b["t"] != "image":
            continue
        path = find_image(b["name"], master)
        if path is None:
            missing.append(b["name"])
        b["path"] = str(path) if path else None
        before = blocks[i - 1]["t"] if i else "page"
        after = blocks[i + 1]["t"] if i + 1 < len(blocks) else "page"
        b["alone"] = before == "page" and after == "page"
    return missing


def _level_headings(blocks: list[dict]) -> None:
    """Set the coarsest depth of the text as the first.

    Depth is nesting, not rank (spec §4.4): a master whose title is its only
    ``#`` has its chapters on ``##``, and a chapter must still look like
    one. The headings of the text, from its first page on, decide.
    """
    first = next((i for i, b in enumerate(blocks) if b["t"] == "page"), 0)
    depths = [b["depth"] for b in blocks[first:] if b["t"] == "heading"]
    shift = min(depths, default=1) - 1
    for b in blocks:
        if b["t"] == "heading":
            b["depth"] = max(1, b["depth"] - shift)


def imprint_title(blocks: list[dict]) -> str:
    """The first line of the source's own title page, where the master has
    one as a ``front-matter`` region and no title in its metadata."""
    for b in blocks:
        if b["t"] == "page":
            return ""
        if b.get("region") == "front-matter" and b["t"] == "para":
            lines, line = [], []
            for r in b["runs"]:
                if r["t"] == "br":
                    lines.append(line)
                    line = []
                else:
                    line.append(r)
            return _plain(lines[0] if lines else line)
    return ""


def _labels_ordered(labels: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for label in labels:
        seen.setdefault(label, None)
    return list(seen)


def _endnote_section(blocks: list[dict], endnotes: dict[int, dict], lang: str) -> list[dict]:
    """The notes behind the text, set on the pages they are printed on.

    A master from Scriptor keeps its notes section as a frame of headings and
    page markers (spec §4.3, Endnotes); each page of the frame receives the
    notes printed on it, under the head of their collection. A master without
    that frame -- written by hand, or translated from one -- gets the section
    set after the last page before the first one printed later than the notes.
    """
    pages = _labels_ordered([n["printed_on"] for _, n in sorted(endnotes.items())])
    on_page: dict[str, list[int]] = {}
    for ident, n in sorted(endnotes.items()):
        on_page.setdefault(n["printed_on"], []).append(ident)
    framed = {b["label"] for b in blocks if b["t"] == "page"} & set(pages)

    def entry(ident: int) -> dict:
        return {"t": "endnote", "id": ident}

    if not framed:
        section: list[dict] = [{"t": "heading", "depth": 1,
                                "runs": [{"t": "text", "s": _NOTES_HEAD.get(lang, "Notes")}],
                                "section": True}]
        current = object()
        for k, label in enumerate(pages):
            section.append({"t": "page", "label": label})
            if k == 0:
                # The section head stands on the first page of the section.
                section.insert(0, section.pop())
            for ident in on_page[label]:
                coll = endnotes[ident]["collection"]
                if coll != current and coll:
                    section.append({"t": "heading", "depth": 2,
                                    "runs": [{"t": "text", "s": coll}], "outlined": False})
                current = coll
                section.append(entry(ident))
        last = max((int(p) for p in pages if p.isdigit()), default=None)
        at = len(blocks)
        if last is not None:
            at = next((i for i, b in enumerate(blocks) if b["t"] == "page"
                       and b["label"].isdigit() and int(b["label"]) > last), len(blocks))
        return blocks[:at] + section + blocks[at:]

    out: list[dict] = []
    current: object = object()
    i = 0
    while i < len(blocks):
        b = blocks[i]
        out.append(b)
        i += 1
        if b["t"] != "page" or b["label"] not in framed:
            continue
        frame = []
        while i < len(blocks) and blocks[i]["t"] != "page":
            frame.append(blocks[i])
            i += 1
        for ident in on_page.get(b["label"], []):
            coll = endnotes[ident]["collection"]
            if coll and coll != current:
                # The head of the collection where the frame has it, with what
                # stands before it; otherwise a head of its own.
                k = next((j for j, f in enumerate(frame) if f["t"] == "heading"
                          and _key(_plain(f["runs"])) == _key(coll)), None)
                if k is None:
                    out.append({"t": "heading", "depth": 2,
                                "runs": [{"t": "text", "s": coll}], "outlined": False})
                else:
                    out.extend(frame[:k + 1])
                    frame = frame[k + 1:]
            current = coll
            out.append(entry(ident))
        out.extend(frame)
    return out


def _flow(blocks: list[dict], endnote_pages: set[str]) -> list[dict]:
    """The blocks for a setting that runs on without the source's pages.

    A page marker becomes a mark in the running text where its page begins;
    a paragraph the page break had cut is one paragraph again. The frame of
    a notes section goes: its notes are set as footnotes where they are cited.
    """
    out: list[dict] = []
    pending: list[str] = []
    in_notes = False
    for b in blocks:
        if b["t"] == "page":
            in_notes = b["label"] in endnote_pages
            if not in_notes:
                pending.append(b["label"])
            continue
        if in_notes:
            continue
        if b["t"] in ("para", "item", "quote"):
            marks = [{"t": "page", "label": p} for p in pending]
            pending = []
            prev = out[-1] if out else None
            if b.get("cont") and prev and prev["t"] in ("para", "item", "quote"):
                prev["runs"] = prev["runs"] + [{"t": "text", "s": " "}] + marks + b["runs"]
                continue
            b = dict(b, runs=marks + b["runs"], cont=False)
        out.append(b)
    return out


def _body_at_arabic(blocks: list[dict]) -> list[dict]:
    """A flowing setting counts its own pages from 1 where the source's text
    begins: at its first page with an Arabic number. The pages with Roman
    numbers before it (a preface, the abbreviations) stay front matter."""
    i = next((k for k, b in enumerate(blocks) if b["t"] == "body"), None)
    if i is None:
        return blocks
    j = next((k for k in range(i + 1, len(blocks))
              if blocks[k]["t"] == "page" and blocks[k]["label"].isdigit()), None)
    if j is None or not any(b["t"] == "page" for b in blocks[i + 1:j]):
        return blocks
    body = dict(blocks[i], front=True)
    return blocks[:i] + blocks[i + 1:j] + [body] + blocks[j:]


def _mark_back(blocks: list[dict], placed: set[int]) -> set[int]:
    """Mark the first anchor of every endnote as the place its number leads
    back to; return the notes so anchored."""
    seen: set[int] = set()

    def walk(runs: list[dict]) -> None:
        for r in runs:
            if r["t"] == "note" and r["id"] in placed and r["id"] not in seen:
                r["back"] = True
                seen.add(r["id"])

    for b in blocks:
        if "runs" in b:
            walk(b["runs"])
        for para in b.get("paras", []):
            walk(para)
        for row in b.get("rows", []):
            for cell in row:
                walk(cell)
    return seen


def _definitions_to_end(text: str) -> str:
    """The definitions gathered at the end, where spec §4.3 has them.

    A master that keeps each definition beside its paragraph (Markdown allows
    it) would otherwise end its body at the first definition, and every word
    after it would be lost from the page without a sign.
    """
    defs = list(DEF_RE.finditer(text))
    if not defs:
        return text
    after = DEF_RE.sub("", text[defs[0].start():]).strip()
    if not after:
        return text
    return (text[:defs[0].start()] + after + "\n\n"
            + "\n\n".join(m.group(0).rstrip() for m in defs) + "\n")


def _count_enrichments(doc, labels: tuple[str, ...], mode: str) -> dict:
    """How many translations and how many other enrichments the text and its
    notes carry, and what the setting does with them."""
    found = [f for part in [doc.body, *(fn.definition for fn in doc.footnotes)]
             for line in part.split("\n") for f in enr.find(line, labels)]
    return {"mode": mode, "translations": sum(f.translation for f in found),
            "other": sum(not f.translation for f in found)}


def _letter_enrichments(blocks: list[dict], lang: str) -> dict[str, str]:
    """The letter every added translation is printed with, in reading order
    through the volume (``enrichments.letter``)."""
    printed: dict[str, str] = {}
    count = 0

    def walk(node) -> None:
        nonlocal count
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            if node.get("t") == "note" and str(node.get("id", "")).startswith("x"):
                count += 1
                printed[node["id"]] = enr.letter(count, lang)
            for value in node.values():
                if isinstance(value, (list, dict)):
                    walk(value)

    walk(blocks)
    return printed


def note_paragraphs(text: str) -> list[list[dict]]:
    """A note added to the colophon as paragraphs of runs: a blank line
    divides two paragraphs, a line break stays one, as a note of this kind
    names a translator on one line and a title on the next. Emphasis is
    Markdown's."""
    out = []
    for para in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = [ln.strip() for ln in para.split("\n") if ln.strip()]
        if not lines:
            continue
        inline = _Inline(None, pages=False)
        runs: list[dict] = []
        for k, line in enumerate(lines):
            if k:
                runs.append({"t": "br"})
            runs += inline.runs(line)
        out.append(runs)
    return out


def document_model(master: str | Path, *, flow: bool = False, note_style: str = "auto",
                   lang: str | None = None, enrichments: str = "notes",
                   note_form: str = "auto", colophon_note: str = "") -> dict:
    """The master at ``master`` as blocks, runs and notes (see module doc).

    With ``flow`` the blocks run on without the source's pages (``_flow``).
    ``note_style`` says on which side of the punctuation the note numbers are
    set (``scriptor.notestyle.resolve``); ``lang``, where the caller sets one,
    is the language whose norm decides it. ``enrichments`` says where the
    enrichments go, translations and the corrigenda the document declares
    (``typeset.enrichments``): ``notes`` gives them a lettered series of their own,
    short ones kept in the text; ``inline`` leaves them all where the master
    has them; ``none`` leaves them out, for the reading edition. ``note_form``
    says how the numbers are printed, raised or raised with a bracket
    (``notestyle.resolve_form``). ``colophon_note`` is what the person who
    orders the setting adds to its colophon (``note_paragraphs``).
    """
    if enrichments not in enr.MODES:
        raise ValueError(f"unknown mode {enrichments!r} for enrichments (known: {', '.join(enr.MODES)})")
    master = Path(master)
    bundle = load_bundle(master)
    if bundle is not None:
        text, metadata = bundle.text, bundle.metadata
        known = {p.label for p in bundle.pages} or None
    else:
        text = master.read_text(encoding="utf-8")
        metadata, known = read_metadata_block(text) or {}, None
    doc = parse_prepared(_definitions_to_end(text))
    original_style = notestyle.declared(metadata)
    original_form = notestyle.declared_form(metadata)
    set_form = notestyle.resolve_form(note_form, original_form)
    spoken = language(doc.body, metadata)
    stated = (metadata.get("language") or "").split("-")[0].lower()
    set_style = notestyle.resolve(note_style, original_style, lang or spoken,
                                  translation=bool(stated) and stated != spoken)
    if set_style:
        doc = parse_prepared(_definitions_to_end(notestyle.convert(text, set_style)))
    sidecar = _notes_sidecar(master)

    lettered_notes: dict[str, list] = {}
    labels = enr.declared(metadata)
    inline = _Inline(known, lettered=lettered_notes if enrichments == "notes" else None,
                     labels=labels, strip=enrichments == "none")
    blocks: list[dict] = []
    for m in BLOCK_RE.finditer(doc.body):
        block = m.group(0)
        region = _region_at(doc.region_marks, m.start())
        opening = OPENING_MARKER_RE.match(block)
        if opening and (known is None or opening.group("label") in known
                        or region == "front-matter"):
            blocks.append({"t": "page", "label": opening.group("label"), "opening": True,
                           **({"fm": True} if region == "front-matter" else {})})
            block = block[opening.end():]
        for b in _block(inline, block, region):
            if region != "main" and b["t"] != "page":
                b["region"] = region
            if region == "front-matter" and b["t"] == "page":
                b["fm"] = True
            if b["t"] == "para" and region in ENTRY_REGIONS:
                b["entry"] = True
            blocks.append(b)
        # Emphasis does not run on over a block boundary: an unclosed "*" is a
        # stray asterisk, not italics for the rest of the book.
        inline.italic = inline.bold = False
    # A page mark that stands last in the front matter, the next region's text
    # right after it, opens the page on which that region begins: "[p. 173]"
    # before "[region: main]" says what it says after it. A blank page of the
    # front matter (a mark with another mark after it) stays where it is.
    for i, b in enumerate(blocks[:-1]):
        after = blocks[i + 1]
        if (b["t"] == "page" and b.get("fm") and after["t"] != "page"
                and after.get("region") != "front-matter"):
            del b["fm"]
    lang = language(doc.body, metadata)
    printed = _letter_enrichments(blocks, lang)
    blocks = _pull_pages_before_headings(blocks)
    missing_images = _place_images(blocks, master)
    blocks, front_pages = _source_front(blocks)
    _level_headings(blocks)
    for b in blocks:
        if b["t"] == "heading" and b["depth"] == 1:
            b["short"] = running_head(_plain(b["runs"]))

    lang = language(doc.body, metadata)
    title = metadata.get("title") or master.stem
    declared = (metadata.get("language") or "").split("-")[0].lower()
    if declared and declared != lang:
        # A translation keeps its source's front matter: the title there is
        # the original's. Its own first heading, near the top, is the title.
        head = next((b for b in blocks[:6] if b["t"] == "heading" and b["depth"] == 1), None)
        if head:
            title = _plain(head["runs"]) or title

    if not metadata.get("title") and imprint_title(blocks):
        title = imprint_title(blocks)
    author = ", ".join(_authors(text, metadata))
    if not author and " - " in master.stem:
        # A master named "Author - Title" in a library folder.
        author = master.stem.split(" - ", 1)[0].strip()

    defined = {fn.ident for fn in doc.footnotes}
    endnotes = {i: n for i, n in sidecar.items() if n["printed_on"] and i in defined}
    blocks, imprint = _front_matter(blocks, title, author)
    if flow:
        blocks = _flow(_body_at_arabic(blocks), {n["printed_on"] for n in endnotes.values()})
    elif endnotes:
        blocks = _endnote_section(blocks, endnotes, lang)
    placed = {b["id"] for b in blocks if b["t"] == "endnote"}
    anchored = _mark_back(blocks, placed)

    notes = {nid: {"printed": printed.get(nid, "*"), "end": False, "back": False,
                   "enrichment": True, "runs": runs} for nid, runs in lettered_notes.items()}
    # In a note an enrichment stays, as a note cannot carry notes; only
    # ``none`` takes it out there too.
    note_inline = _Inline(known, pages=False, labels=labels, strip=enrichments == "none")
    for fn in doc.footnotes:
        note_inline.italic = note_inline.bold = False
        n = sidecar.get(fn.ident, {})
        # The printed number 0 is a note without one -- an asterisk note, a
        # contribution's note of thanks -- and is set as an asterisk.
        number = n.get("number") or str(fn.ident)
        if number == "0":
            number = "*"
        number = notestyle.printed_form(number, set_form)
        notes[str(fn.ident)] = {"printed": number,
                                "end": fn.ident in placed,
                                "back": fn.ident in anchored,
                                "runs": _trim(note_inline.runs(" ".join(fn.definition.split())))}

    return {
        "meta": {
            "title": title,
            "author": author,
            "published_in": metadata.get("journal") or metadata.get("publisher") or "",
            "lang": lang,
            "format_version": metadata.get("format_version", ""),
            "master": master.name,
            # The original as the colophon cites it (``colophon.citation``):
            # a translation names the original's title in ``original_title``.
            "original": {"authors": _authors(text, metadata), **{
                k: metadata[k] for k in ("title", "journal", "publisher", "place", "year",
                                         "published", "date", "doi") if metadata.get(k)},
                **({"title": metadata["original_title"]} if metadata.get("original_title") else {}),
                **{k: metadata[k] for k in ("translator", "translated_with") if metadata.get(k)},
                **({"language": metadata["original_language"]} if metadata.get("original_language") else {})},
            "flow": flow,
            "section_break": _section_form(metadata.get("section_break")),
            "section_mark": SECTION_MARKS.get(_section_form(metadata.get("section_break"))) or SECTION_MARKS["asterisks"],
            "note_style": {"original": original_style, "set": set_style},
            "note_form": {"original": original_form, "set": set_form},
            "lettered": len(lettered_notes),
            # What the text carries, whatever the setting does with it.
            "enrichments": _count_enrichments(doc, labels, enrichments),
            "short_title": running_head(title),
            # An essay is a text of one chapter at most: it is set plain by
            # default, a book ornamented (typeset.DESIGNS).
            "essay": sum(b["t"] == "heading" and b["depth"] == 1 for b in blocks) <= 1,
            # The left-hand head: the volume's title, or for an essay -- a text
            # of one chapter at most -- its author, as journals set it.
            "verso": (running_head(author) if author and sum(
                b["t"] == "heading" and b["depth"] == 1 for b in blocks) <= 1
                else running_head(title)),
        },
        "imprint": imprint,
        "colophon_note": note_paragraphs(colophon_note),
        "front_pages": front_pages,
        "blocks": blocks,
        "notes": notes,
        "missing_images": missing_images,
    }
