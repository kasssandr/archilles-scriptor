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
  with 0 printed as an asterisk (a title note).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from scriptor.document import load_bundle, parse_prepared
from scriptor.reflow.regions import read_metadata_block

_MARKER = r"\[p\. (?P<label>[^\]\n]+)\](?:\{#[^}\n]*\})?"
MARKER_ONLY_RE = re.compile(rf"^{_MARKER}$")
OPENING_MARKER_RE = re.compile(rf"^{_MARKER}[ \t]+")
HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
TABLE_LINE_RE = re.compile(r"^[ \t]*\|.*\|[ \t]*$")
TABLE_RULE_RE = re.compile(r"^[ \t]*\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*$")
ITEM_RE = re.compile(r"^([ \t]*)[-*+][ \t]+(.*)$")
QUOTE_RE = re.compile(r"^>[ \t]?(.*)$")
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

    def __init__(self, known_labels: set[str] | None, pages: bool = True) -> None:
        self.known = known_labels
        self.pages = pages
        self.italic = False
        self.bold = False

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

    def runs(self, text: str) -> list[dict]:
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


def _printed_numbers(master: Path) -> dict[int, str]:
    sidecar = master.with_name(master.name + ".notes.json")
    if not sidecar.exists():
        return {}
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    return {int(n["id"]): str(n["number"]) for n in payload.get("notes", [])
            if n.get("number") is not None}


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
            runs.append({"t": "br"} if keep_lines else {"t": "text", "s": " "})
        runs.extend(inline.runs(line.strip()))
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
        if len(lines) == 1 and (inline.known is None or m.group("label") in inline.known):
            return [{"t": "page", "label": m.group("label")}]
    if len(lines) == 1 and (m := HEADING_RE.match(first)):
        return [{"t": "heading", "depth": len(m.group(1)), "runs": _trim(inline.runs(m.group(2)))}]
    if all(TABLE_LINE_RE.match(ln) for ln in lines):
        rows = [_cells(ln) for ln in lines if not TABLE_RULE_RE.match(ln)]
        cols = max(len(r) for r in rows)
        return [{"t": "table", "cols": cols,
                 "rows": [[_trim(inline.runs(c)) for c in r + [""] * (cols - len(r))]
                          for r in rows]}]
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
        out = []
        for b in _paragraph(inline, [QUOTE_RE.match(ln).group(1) for ln in lines], False):
            out.append({**b, "t": "quote"} if b["t"] == "para" else b)
        return out
    return _paragraph(inline, lines, keep_lines=region == "front-matter")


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


def document_model(master: str | Path) -> dict:
    """The master at ``master`` as blocks, runs and notes (see module doc)."""
    master = Path(master)
    bundle = load_bundle(master)
    if bundle is not None:
        text, metadata = bundle.text, bundle.metadata
        known = {p.label for p in bundle.pages} or None
    else:
        text = master.read_text(encoding="utf-8")
        metadata, known = read_metadata_block(text) or {}, None
    doc = parse_prepared(text)
    printed = _printed_numbers(master)

    inline = _Inline(known)
    blocks: list[dict] = []
    for m in BLOCK_RE.finditer(doc.body):
        block = m.group(0)
        region = _region_at(doc.region_marks, m.start())
        opening = OPENING_MARKER_RE.match(block)
        if opening and (known is None or opening.group("label") in known):
            blocks.append({"t": "page", "label": opening.group("label"), "opening": True})
            block = block[opening.end():]
        blocks.extend(_block(inline, block, region))
        # Emphasis does not run on over a block boundary: an unclosed "*" is a
        # stray asterisk, not italics for the rest of the book.
        inline.italic = inline.bold = False
    blocks = _pull_pages_before_headings(blocks)

    first = next((b for b in blocks if b["t"] == "page"), None)
    if first is not None:
        first["first"] = True

    notes = {}
    note_inline = _Inline(known, pages=False)
    for fn in doc.footnotes:
        note_inline.italic = note_inline.bold = False
        number = printed.get(fn.ident, "*" if fn.ident == 0 else str(fn.ident))
        notes[str(fn.ident)] = {"printed": number,
                                "runs": _trim(note_inline.runs(" ".join(fn.definition.split())))}

    lang = language(doc.body, metadata)
    title = metadata.get("title") or master.stem
    declared = (metadata.get("language") or "").split("-")[0].lower()
    if declared and declared != lang:
        # A translation keeps its source's front matter: the title there is
        # the original's. Its own first heading, near the top, is the title.
        head = next((b for b in blocks[:6] if b["t"] == "heading" and b["depth"] == 1), None)
        if head:
            title = "".join(r["s"] for r in head["runs"] if r["t"] == "text").strip() or title
    return {
        "meta": {
            "title": title,
            "author": ", ".join(_authors(text, metadata)),
            "source": metadata.get("journal") or metadata.get("publisher") or "",
            "lang": lang,
            "format_version": metadata.get("format_version", ""),
            "master": master.name,
        },
        "blocks": blocks,
        "notes": notes,
    }
