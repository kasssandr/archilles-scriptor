"""``scriptor docx``: a prepared document as a Word document, for further work.

The text runs on, as in the EPUB and the flowing PDF; what it keeps is what
a scholar cites by:

* where a page of the source begins, its number stands in brackets in the
  text, in a character style of its own (``Original page``) that can be found,
  shown or hidden at once, and a bookmark (``p_127``) leads there;
* the notes are real footnotes with the numbers the source printed: Word
  counts them itself where the source counts on (and anew in every section
  where the source begins again from 1), and a note the source numbers
  otherwise -- an asterisk, a gap, a bracket -- keeps its printed mark;
* the enrichments, in the study edition, are footnotes lettered a, b, c
  through the volume, beside the author's numbered ones at the foot of the
  page;
* headings carry Word's own heading styles, so that the navigation pane, a
  table of contents and Google Docs' outline know them; a source with a
  contents page gets a table of contents in its place, without page numbers,
  since the pages of a text that runs on are not the ones to cite.

Built from the same model as the EPUB (``document_model`` with ``flow``),
with the standard library, and PyMuPDF for the size of an image: the document
is a handful of XML parts in a ZIP.
"""
from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from scriptor.typeset import colophon
from scriptor.typeset.model import document_model

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = (f'xmlns:w="{W_NS}" xmlns:r="{R_NS}" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

# The page: A4 with margins of 25 mm, in twentieths of a point (twips).
PAGE_W, PAGE_H, MARGIN = 11906, 16838, 1418
TEXT_EMU = (PAGE_W - 2 * MARGIN) * 635          # the text's width in EMU
MAX_IMG_H = 220 * 36000                          # 220 mm, so a caption fits

# A font every Word, LibreOffice and Google Docs has.
FONT = "Times New Roman"

WORDS = {
    "de": {"contents": "Inhalt"},
    "en": {"contents": "Contents"},
}

# Word's tags for the languages a master names by their code alone.
_LANG_TAGS = {"de": "de-DE", "en": "en-US", "fr": "fr-FR", "it": "it-IT", "es": "es-ES",
              "pt": "pt-PT", "nl": "nl-NL", "pl": "pl-PL", "cs": "cs-CZ", "ru": "ru-RU",
              "he": "he-IL", "el": "el-GR", "grc": "el-GR", "la": "la", "ar": "ar-SA"}
_RTL = {"he", "ar", "yi", "arc", "syc"}
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".bmp": "image/bmp", ".tif": "image/tiff",
                ".tiff": "image/tiff"}
# Characters XML 1.0 does not allow.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _x(s: str) -> str:
    return html.escape(_CONTROL.sub("", s), quote=True)


def _tag(lang: str | None) -> str:
    code = (lang or "").strip()
    return _LANG_TAGS.get(code.lower(), code) if code else ""


def _t(s: str) -> str:
    return f'<w:t xml:space="preserve">{_x(s)}</w:t>'


@dataclass
class DocxReport:
    out: Path
    pages: int = 0          # page marks of the source
    notes: int = 0          # the author's notes as footnotes
    marked: int = 0         # of them, those that keep a printed mark of their own
    lettered: int = 0       # enrichments as lettered footnotes
    sections: int = 1       # where the source's notes begin again from 1, a section each
    images: int = 0
    missing_images: list[str] = field(default_factory=list)
    note_style: dict | None = None
    note_form: dict | None = None

    def text(self) -> str:
        lines = [f"Written: {self.out}",
                 f"Word: {self.pages} pages of the original marked, {self.notes} notes as footnotes"
                 + (f" ({self.marked} with their printed mark)" if self.marked else "")
                 + (f", {self.lettered} enrichments as lettered footnotes" if self.lettered else "")
                 + (f", notes counted anew in {self.sections} sections" if self.sections > 1 else "")
                 + f", {self.images} images"]
        if self.missing_images:
            lines.append("Images not found or not for Word (left out): "
                         + ", ".join(self.missing_images))
        from scriptor.notestyle import report, report_form

        return "\n".join(lines + report(self.note_style) + report_form(self.note_form))


class _Writer:
    """Turns the model's blocks into the paragraphs of ``word/document.xml``
    and the footnotes of ``word/footnotes.xml``."""

    def __init__(self, model: dict, lang: str):
        self.model = model
        self.notes = model["notes"]
        self.lang = lang
        self.body: list[str] = []
        self.footnotes: list[str] = []
        self.cited: dict[str, int] = {}      # note id -> footnote id
        self.counted = 0                     # notes Word has counted in this section
        self.breaks: list[int] = []          # where a section ends: before body[i]
        self.last_note = -1                  # body index of the last block citing a note
        self.last_heading = -1               # body index of the last heading
        self.block = 0                       # body index of the block being written
        self.marked = 0
        self.lettered = 0
        self.page_count = 0
        self.page_ids: dict[str, int] = {}
        self.bookmarks = 0
        self.heads: list[tuple[int, str, str]] = []   # (depth, text, bookmark)
        self.images: list[tuple[str, Path, int, int]] = []  # (rel id, path, cx, cy)
        self.missing: list[str] = []
        self.toc_at: int | None = None

    # runs -------------------------------------------------------------------
    def runs(self, rs: list[dict], in_note: bool = False) -> str:
        out = []
        for r in rs:
            t = r["t"]
            if t == "text":
                # In the order Word's schema wants them.
                props = ""
                if r.get("b"):
                    props += "<w:b/><w:bCs/>"
                if r.get("i"):
                    props += "<w:i/><w:iCs/>"
                if r.get("lang"):
                    if r["lang"].split("-")[0].lower() in _RTL:
                        props += f'<w:rtl/><w:lang w:bidi="{_x(_tag(r["lang"]))}"/>'
                    else:
                        props += f'<w:lang w:val="{_x(_tag(r["lang"]))}"/>'
                out.append(f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{_t(r['s'])}</w:r>")
            elif t == "br":
                out.append("<w:r><w:br/></w:r>")
            elif t == "page":
                out.append(self.page(r["label"]))
            elif t == "note" and not in_note:
                out.append(self.noteref(str(r["id"])))
        return "".join(out)

    def page(self, label: str) -> str:
        self.page_count += 1
        k = self.page_ids.get(label, 0) + 1
        self.page_ids[label] = k
        name = "p_" + re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_") + (f"_{k}" if k > 1 else "")
        self.bookmarks += 1
        b = self.bookmarks
        # A bookmark at the point where the page begins, not around its
        # number: LibreOffice draws a bookmark around text as brackets of
        # its own, so that "[398]" would show as "[[398]]".
        return (f'<w:bookmarkStart w:id="{b}" w:name="{_x(name[:40])}"/><w:bookmarkEnd w:id="{b}"/>'
                f'<w:r><w:rPr><w:rStyle w:val="OriginalPage"/></w:rPr>{_t("[" + label + "]")}</w:r>'
                f'<w:r>{_t(" ")}</w:r>')

    def noteref(self, nid: str) -> str:
        n = self.notes.get(nid)
        style = '<w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
        if n is None:
            return f"<w:r>{style}{_t(nid)}</w:r>"
        if nid in self.cited:
            # Cited again: its mark, raised; the note stands where it was first cited.
            return f"<w:r>{style}{_t(n['printed'])}</w:r>"
        fid = len(self.footnotes) + 1
        self.cited[nid] = fid
        printed = n["printed"]
        own = n.get("enrichment") or not self.counts(printed)
        if n.get("enrichment"):
            self.lettered += 1
        elif own:
            self.marked += 1
        # A note with a mark of its own carries the mark at its head as text,
        # as Word writes it, and LibreOffice too. LibreOffice, reading the
        # file again, sets its own mark before it and shows it twice ("ee"),
        # its own files no less than these.
        mark = (f"<w:r>{style}{_t(printed)}</w:r>" if own
                else f"<w:r>{style}<w:footnoteRef/></w:r>")
        self.footnotes.append(
            f'<w:footnote w:id="{fid}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>'
            f"{mark}<w:r>{_t(' ')}</w:r>{self.runs(n['runs'], in_note=True)}</w:p></w:footnote>")
        if own:
            return (f'<w:r>{style}<w:footnoteReference w:customMarkFollows="1" w:id="{fid}"/>'
                    f"{_t(printed)}</w:r>")
        return f'<w:r>{style}<w:footnoteReference w:id="{fid}"/></w:r>'

    def counts(self, printed: str) -> bool:
        """Can Word count this note itself? Where the source counts on, yes;
        where it begins again from 1, from a new section on."""
        if printed == str(self.counted + 1):
            self.counted += 1
            self.last_note = self.block
            return True
        if printed == "1":
            # The section ends before the heading that opens the part, if
            # one stands after the last note; else before this block.
            at = self.last_heading if self.last_heading > self.last_note else self.block
            if not self.breaks or at > self.breaks[-1]:
                self.breaks.append(at)
                self.counted = 1
                self.last_note = self.block
                return True
        return False

    # blocks -------------------------------------------------------------------
    def para(self, runs: str, style: str | None = None, extra: str = "") -> None:
        ppr = (f'<w:pStyle w:val="{style}"/>' if style else "") + extra
        self.body.append(f"<w:p>{f'<w:pPr>{ppr}</w:pPr>' if ppr else ''}{runs}</w:p>")

    def page_break(self) -> None:
        if self.body and not self.body[-1].endswith('<w:br w:type="page"/></w:r></w:p>'):
            self.body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    def heading(self, b: dict) -> None:
        depth = min(max(b["depth"], 1), 6)
        self.last_heading = self.block
        text = "".join(r.get("s", "") for r in b["runs"] if r["t"] == "text").strip()
        runs = self.runs(b["runs"])
        if b.get("outlined", True):
            self.bookmarks += 1
            mark = f"_Toc{self.bookmarks}"
            self.heads.append((depth, text, mark))
            runs = (f'<w:bookmarkStart w:id="{self.bookmarks}" w:name="{mark}"/>{runs}'
                    f'<w:bookmarkEnd w:id="{self.bookmarks}"/>')
        self.para(runs, f"Heading{depth}")

    def blocks(self, blocks: list[dict]) -> None:
        first = True
        for b in blocks:
            self.block = len(self.body)
            t = b["t"]
            if t == "body":
                first = True
            elif t == "break":
                self.page_break()
                first = True
            elif t == "heading":
                self.heading(b)
                first = True
            elif t == "para":
                self.para(self.runs(b["runs"]), "Entry" if b.get("entry") else
                          "FirstParagraph" if first or b.get("cont") else None)
                first = False
            elif t == "quote":
                style = "Verse" if b.get("verse") else "Quote"
                gap = ('<w:spacing w:before="160"/>'
                       if b.get("verse") and b.get("gap") == "stanza" else "")
                self.para(self.runs(b["runs"]), style, gap)
                first = True
            elif t == "section":
                blank = self.model["meta"].get("section_break") == "blank"
                self.para(self.runs([{"t": "text", "s": "" if blank else self.model["meta"].get("section_mark", "*  *  *")}]),
                          None, '<w:jc w:val="center"/>')
                first = True
            elif t == "attribution":
                self.para(self.runs(b["runs"]), "QuoteAttribution")
                first = True
            elif t == "item":
                level = min(int(b.get("level", 0) or 0), 3)
                self.para(self.runs(b["runs"]), "ListParagraph",
                          f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="1"/></w:numPr>')
                first = True
            elif t == "table":
                self.table(b)
                first = True
            elif t in ("image", "titleimage"):
                self.image(b)
            elif t == "dedication":
                self.page_break()
                for p in b["paras"]:
                    self.para(self.runs(p), "Dedication")
                self.page_break()
                first = True
            elif t == "toc":
                self.page_break()
                self.toc_at = len(self.body)
                self.body.append("")          # filled in when the headings are known
                self.page_break()
            elif t == "endnote":  # not in a flowing model; kept for safety
                note = self.notes.get(str(b["id"]))
                if note:
                    self.para(self.runs(note["runs"], in_note=True))
            # "page" blocks: the page runs stand for them

    def table(self, b: dict) -> None:
        head = b.get("head", 0)
        cols = max((len(r) for r in b["rows"]), default=1)
        width = (PAGE_W - 2 * MARGIN) // cols
        rows = []
        for i, row in enumerate(b["rows"]):
            cells = "".join(
                f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
                f'<w:p><w:pPr><w:pStyle w:val="TableText"/></w:pPr>'
                f"{self.runs(c) if i >= head else self.runs([dict(r, b=True) for r in c])}"
                "</w:p></w:tc>" for c in row)
            cells += "".join(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
                             "<w:p/></w:tc>" for _ in range(cols - len(row)))
            trpr = "<w:trPr><w:tblHeader/></w:trPr>" if i < head else ""
            rows.append(f"<w:tr>{trpr}{cells}</w:tr>")
        grid = "".join(f'<w:gridCol w:w="{width}"/>' for _ in range(cols))
        self.body.append(
            '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/>'
            '<w:jc w:val="center"/></w:tblPr>'
            f"<w:tblGrid>{grid}</w:tblGrid>{''.join(rows)}</w:tbl>")
        # Word wants a paragraph between two tables and after the last.
        self.body.append('<w:p><w:pPr><w:pStyle w:val="FirstParagraph"/></w:pPr></w:p>')

    def image(self, b: dict) -> None:
        path = Path(b["path"]) if b.get("path") else None
        if path is None:
            return
        if path.suffix.lower() not in _IMAGE_TYPES or not path.is_file():
            self.missing.append(path.name)
            return
        try:
            import pymupdf

            pix = pymupdf.Pixmap(str(path))
            px_w, px_h = pix.width, pix.height
        except Exception:  # an image PyMuPDF cannot read is one Word may not read either
            self.missing.append(path.name)
            return
        # At 150 dots to the inch, no wider than the text, no higher than MAX_IMG_H.
        cx = int(px_w / 150 * 914400)
        cy = int(px_h / 150 * 914400)
        scale = min(1.0, TEXT_EMU / cx if cx else 1.0, MAX_IMG_H / cy if cy else 1.0)
        cx, cy = int(cx * scale), int(cy * scale)
        rid = f"rIdImg{len(self.images) + 1}"
        self.images.append((rid, path, cx, cy))
        n = len(self.images)
        alt = _x(b.get("alt") or "")
        drawing = (
            f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="Picture {n}" descr="{alt}"/>'
            '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="{_x(path.name)}"/><pic:cNvPicPr/>'
            f'</pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/>'
            '</a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/>'
            f'<a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
            "</a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>"
            "</w:drawing></w:r>")
        self.para(drawing, "Figure")

    # the table of contents ------------------------------------------------------
    def toc(self, title: str) -> str:
        """A table of contents as Word makes one (a TOC field), already filled
        with the headings of the first two depths, without page numbers."""
        entries = [(d, text, mark) for d, text, mark in self.heads if d <= 2]
        out = [f'<w:p><w:pPr><w:pStyle w:val="TOCHeading"/></w:pPr><w:r>{_t(title)}</w:r></w:p>']
        begin = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                 '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-2" \\h \\n </w:instrText></w:r>'
                 '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
        end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        if not entries:
            return "".join(out) + f"<w:p>{begin}{end}</w:p>"
        for k, (depth, text, mark) in enumerate(entries):
            link = f'<w:hyperlink w:anchor="{mark}" w:history="1"><w:r>{_t(text or "…")}</w:r></w:hyperlink>'
            out.append(f'<w:p><w:pPr><w:pStyle w:val="TOC{depth}"/></w:pPr>'
                       f"{begin if k == 0 else ''}{link}{end if k == len(entries) - 1 else ''}</w:p>")
        return "".join(out)


def _section(restart: bool) -> str:
    """The properties of a section: the page, and, where the notes are
    counted anew in every section, that."""
    numbering = '<w:footnotePr><w:numRestart w:val="eachSect"/></w:footnotePr>' if restart else ""
    return (f'<w:sectPr>{numbering}<w:type w:val="continuous"/>'
            f'<w:pgSz w:w="{PAGE_W}" w:h="{PAGE_H}"/>'
            f'<w:pgMar w:top="{MARGIN}" w:right="{MARGIN}" w:bottom="{MARGIN}" w:left="{MARGIN}" '
            'w:header="709" w:footer="709" w:gutter="0"/></w:sectPr>')


def _styles(tag: str) -> str:
    def para(sid, name, ppr="", rpr="", based="Normal", nxt=None, extra=""):
        return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/>'
                + (f'<w:basedOn w:val="{based}"/>' if based else "")
                + (f'<w:next w:val="{nxt}"/>' if nxt else "") + extra
                + (f"<w:pPr>{ppr}</w:pPr>" if ppr else "") + (f"<w:rPr>{rpr}</w:rPr>" if rpr else "")
                + "</w:style>")

    plain = '<w:ind w:firstLine="0"/>'
    heads = []
    for d in range(1, 7):
        rpr = {1: '<w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/>',
               2: "<w:i/><w:iCs/>"}.get(d, "<w:smallCaps/>")
        before = {1: 480, 2: 360}.get(d, 280)
        heads.append(para(f"Heading{d}", f"heading {d}",
                          f'<w:keepNext/><w:keepLines/><w:spacing w:before="{before}" w:after="160"/>'
                          f'{plain}<w:jc w:val="left"/><w:outlineLvl w:val="{d - 1}"/>',
                          rpr, nxt="FirstParagraph", extra="<w:uiPriority w:val=\"9\"/><w:qFormat/>"))
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles {NS}>'
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        f'<w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:eastAsia="{FONT}" w:cs="{FONT}"/>'
        f'<w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="{tag}" w:bidi="he-IL"/>'
        "</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>"
        '<w:spacing w:after="0" w:line="300" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/>'
        '<w:pPr><w:ind w:firstLine="288"/><w:jc w:val="both"/></w:pPr></w:style>'
        '<w:style w:type="character" w:default="1" w:styleId="DefaultParagraphFont">'
        '<w:name w:val="Default Paragraph Font"/><w:uiPriority w:val="1"/><w:semiHidden/></w:style>'
        + para("FirstParagraph", "First Paragraph", plain, nxt="Normal")
        + "".join(heads)
        + para("Title", "Title", f'<w:spacing w:before="2400" w:after="240"/>{plain}<w:jc w:val="center"/>',
               '<w:b/><w:bCs/><w:sz w:val="40"/><w:szCs w:val="40"/>', extra="<w:qFormat/>")
        + para("Author", "Author", f'{plain}<w:jc w:val="center"/>', '<w:sz w:val="28"/><w:szCs w:val="28"/>')
        + para("Subtitle", "Subtitle", f'<w:spacing w:before="240"/>{plain}<w:jc w:val="center"/>',
               "<w:i/><w:iCs/>", extra="<w:qFormat/>")
        + para("Imprint", "Imprint", f'<w:spacing w:after="120"/>{plain}<w:jc w:val="left"/>',
               '<w:sz w:val="20"/><w:szCs w:val="20"/>')
        + para("Colophon", "Colophon", f'<w:spacing w:before="240"/>{plain}<w:jc w:val="left"/>',
               '<w:sz w:val="20"/><w:szCs w:val="20"/>', based="Imprint")
        + para("Quote", "Quote", '<w:spacing w:before="120" w:after="120"/>'
               '<w:ind w:left="567" w:right="567" w:firstLine="0"/>',
               '<w:sz w:val="22"/><w:szCs w:val="22"/>', extra="<w:qFormat/>")
        + para("Verse", "Verse", '<w:ind w:left="851" w:hanging="284"/><w:jc w:val="left"/>',
               based="Quote")
        + para("QuoteAttribution", "Quote Attribution", '<w:spacing w:after="120"/><w:ind w:right="567" '
               'w:firstLine="0"/><w:jc w:val="right"/>', based="Quote")
        + para("Entry", "Entry", '<w:ind w:left="360" w:hanging="360"/>')
        + para("ListParagraph", "List Paragraph", '<w:ind w:firstLine="0"/><w:jc w:val="left"/>')
        + para("Dedication", "Dedication", f'<w:spacing w:before="120"/>{plain}<w:jc w:val="center"/>')
        + para("Figure", "Figure", f'<w:spacing w:before="120" w:after="120"/>{plain}<w:jc w:val="center"/>')
        + para("TableText", "Table Text", f'{plain}<w:jc w:val="left"/>',
               '<w:sz w:val="20"/><w:szCs w:val="20"/>')
        + para("TOCHeading", "TOC Heading", '<w:spacing w:after="240"/>', based="Heading1",
               nxt="Normal")
        + para("TOC1", "toc 1", f'<w:spacing w:after="60"/>{plain}<w:jc w:val="left"/>')
        + para("TOC2", "toc 2", '<w:ind w:left="284" w:firstLine="0"/><w:jc w:val="left"/>')
        + para("FootnoteText", "footnote text", '<w:ind w:firstLine="0"/>',
               '<w:sz w:val="20"/><w:szCs w:val="20"/>')
        + '<w:style w:type="character" w:styleId="FootnoteReference"><w:name w:val="footnote reference"/>'
          '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>'
        + '<w:style w:type="character" w:customStyle="1" w:styleId="OriginalPage"><w:name w:val="Original page"/>'
          '<w:rPr><w:i w:val="0"/><w:color w:val="6E6E6E"/><w:sz w:val="16"/><w:szCs w:val="16"/></w:rPr></w:style>'
        + '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders>'
        + "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="777777"/>'
                  for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        + '</w:tblBorders><w:tblCellMar><w:left w:w="85" w:type="dxa"/><w:right w:w="85" w:type="dxa"/>'
          "</w:tblCellMar></w:tblPr></w:style>"
        + "</w:styles>")


def _numbering() -> str:
    marks = ["•", "–", "◦", "–"]
    levels = "".join(
        f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
        f'<w:lvlText w:val="{m}"/><w:lvlJc w:val="left"/>'
        f'<w:pPr><w:ind w:left="{360 + 360 * i}" w:hanging="360"/></w:pPr></w:lvl>'
        for i, m in enumerate(marks))
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:numbering {NS}>'
            f'<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>{levels}'
            '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')


def _footnotes(notes: list[str]) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:footnotes {NS}>'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:pPr><w:spacing w:after="0" '
            'w:line="240" w:lineRule="auto"/></w:pPr><w:r><w:separator/></w:r></w:p></w:footnote>'
            '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:pPr><w:spacing w:after="0" '
            'w:line="240" w:lineRule="auto"/></w:pPr><w:r><w:continuationSeparator/></w:r></w:p>'
            "</w:footnote>" + "".join(notes) + "</w:footnotes>")


def _settings(tag: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings {NS}>'
            '<w:autoHyphenation/><w:defaultTabStop w:val="709"/>'
            '<w:characterSpacingControl w:val="doNotCompress"/>'
            '<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr>'
            '<w:compat><w:compatSetting w:name="compatibilityMode" '
            'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat>'
            f'<w:themeFontLang w:val="{tag}"/></w:settings>')


def write_docx(master: str | Path, out: str | Path, *, lang: str | None = None,
               note_style: str = "auto", enrichments: str = "notes",
               note_form: str = "auto", colophon_note: str = "") -> DocxReport:
    """Write ``master`` as a Word document at ``out`` (see module doc);
    ``colophon_note`` is added to the colophon behind the citation."""
    master, out = Path(master), Path(out)
    model = document_model(master, flow=True, note_style=note_style, lang=lang, enrichments=enrichments,
                           note_form=note_form, colophon_note=colophon_note)
    meta = model["meta"]
    lang = (lang or meta["lang"] or "en").split("-")[0]
    tag = _tag(lang) or "en-US"
    words = WORDS[colophon.language(lang)]
    w = _Writer(model, lang)

    blocks = model["blocks"]
    titleimage = next((b for b in blocks if b["t"] == "titleimage"), None)
    if titleimage and titleimage.get("path"):
        w.image(titleimage)
        w.page_break()
    cited = colophon.citation(meta.get("original"), lang)

    def provenance() -> None:
        if cited:
            w.para(f"<w:r>{_t(cited)}</w:r>", "Colophon")
        for p in model["colophon_note"]:
            w.para(w.runs(p), "Colophon")
        w.para(f"<w:r>{_t(colophon.docx(model, lang))}</w:r>", "Colophon")

    # The source's own front matter, page by page (model._source_front); its
    # title page, where it has one, stands for the one set from the metadata.
    front_pages = model.get("front_pages") or []
    if not any(fp["kind"] == "title" for fp in front_pages):
        w.para(f"<w:r>{_t(meta['title'])}</w:r>", "Title")
        if meta["author"]:
            w.para(f"<w:r>{_t(meta['author'])}</w:r>", "Author")
        if meta.get("published_in"):
            w.para(f"<w:r>{_t(meta['published_in'])}</w:r>", "Subtitle")
        w.page_break()
        for p in model.get("imprint", []):
            w.para(w.runs(p), "Imprint")
        provenance()
        w.page_break()
    for k, fp in enumerate(front_pages):
        kind = fp["kind"]
        style = {"title": None, "imprint": "Imprint", "short": "Dedication"}.get(kind)
        for b in fp["blocks"]:
            if b["t"] == "heading":
                w.para(w.runs(b["runs"]), "Title" if b["depth"] == 1 else "Subtitle")
            elif b["t"] == "image":
                w.image(b)
            elif b.get("runs") is not None:
                w.para(w.runs(b["runs"]), style or ("Subtitle" if kind == "title" else None))
        if kind == "imprint":
            provenance()
        w.page_break()
        following = front_pages[k + 1] if k + 1 < len(front_pages) else None
        if kind == "title" and (not following or following["kind"] != "imprint"):
            provenance()
            w.page_break()
    rest = [b for b in blocks if b["t"] != "titleimage"]
    i_body = next((k for k, b in enumerate(rest) if b["t"] == "body"), 0)
    w.blocks(rest[:i_body])
    if i_body:
        w.page_break()
    w.blocks(rest[i_body:])
    if w.toc_at is not None:
        w.body[w.toc_at] = w.toc(words["contents"])

    # A section ends before every place where the source counts its notes from 1 again.
    body = list(w.body)
    restart = bool(w.breaks)
    for at in reversed(w.breaks):
        if at > 0:
            body.insert(at, '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" '
                            f'w:lineRule="exact"/>{_section(restart)}</w:pPr></w:p>')
    sections = 1 + sum(1 for at in w.breaks if at > 0)
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document {NS}>'
                f"<w:body>{''.join(body)}{_section(restart)}</w:body></w:document>")

    rels = [("rIdStyles", "styles", "styles.xml"), ("rIdSettings", "settings", "settings.xml"),
            ("rIdFootnotes", "footnotes", "footnotes.xml"),
            ("rIdNumbering", "numbering", "numbering.xml")]
    media = []
    for k, (rid, path, _, _) in enumerate(w.images):
        name = f"media/image{k + 1}{path.suffix.lower()}"
        rels.append((rid, "image", name))
        media.append((name, path))
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(f'<Relationship Id="{rid}" Type="{REL}/{kind}" Target="{target}"/>'
                          for rid, kind, target in rels) + "</Relationships>")
    defaults = "".join(f'<Default Extension="{ext.lstrip(".")}" ContentType="{ct}"/>'
                       for ext, ct in _IMAGE_TYPES.items())
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             f'<Default Extension="xml" ContentType="application/xml"/>{defaults}'
             f'<Override PartName="/word/document.xml" ContentType="{main}.document.main+xml"/>'
             f'<Override PartName="/word/styles.xml" ContentType="{main}.styles+xml"/>'
             f'<Override PartName="/word/settings.xml" ContentType="{main}.settings+xml"/>'
             f'<Override PartName="/word/footnotes.xml" ContentType="{main}.footnotes+xml"/>'
             f'<Override PartName="/word/numbering.xml" ContentType="{main}.numbering+xml"/>'
             '<Override PartName="/docProps/core.xml" '
             'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
             '<Override PartName="/docProps/app.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
             "</Types>")
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/>'
                 '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/'
                 'relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                 f'<Relationship Id="rId3" Type="{REL}/extended-properties" Target="docProps/app.xml"/>'
                 "</Relationships>")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
            'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/'
            f'XMLSchema-instance"><dc:title>{_x(meta["title"])}</dc:title>'
            + (f"<dc:creator>{_x(meta['author'])}</dc:creator>" if meta["author"] else "")
            + (f"<dc:description>{_x(meta['published_in'])}</dc:description>" if meta.get("published_in") else "")
            + f"<dc:language>{_x(tag)}</dc:language>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified>'
            "</cp:coreProperties>")
    app = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
           "<Application>Scriptor</Application></Properties>")

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
        z.writestr("word/document.xml", document)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/styles.xml", _styles(tag))
        z.writestr("word/settings.xml", _settings(tag))
        z.writestr("word/footnotes.xml", _footnotes(w.footnotes))
        z.writestr("word/numbering.xml", _numbering())
        for name, path in media:
            z.write(path, f"word/{name}")
    authors = len(w.footnotes) - w.lettered
    return DocxReport(out=out, pages=w.page_count, notes=authors, marked=w.marked,
                      lettered=w.lettered, sections=sections, images=len(w.images),
                      missing_images=model["missing_images"] + w.missing,
                      note_style=meta.get("note_style"), note_form=meta.get("note_form"))


def main(src: Path, out: Path | None, lang: str | None, note_style: str = "auto",
         enrichments: str = "notes", note_form: str = "auto", colophon_note: str = "") -> int:
    out = out or Path.cwd() / f"{src.stem}.docx"
    print(write_docx(src, out, lang=lang, note_style=note_style, enrichments=enrichments,
                     note_form=note_form, colophon_note=colophon_note).text())
    return 0
