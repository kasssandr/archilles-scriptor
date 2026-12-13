"""``scriptor epub``: a prepared document as an EPUB 3 that keeps the source's pages.

The text flows to the width of any screen, as the flowing PDF setting does
on paper; what it keeps is the address of every page of the source:

* every page the source begins is a page break in the EPUB's page list
  (``nav`` ``page-list``), so that a reader such as KOReader, Thorium or
  Apple Books shows "p. 127" and goes there; in the text the number stands
  in brackets, small and grey, as in the flowing PDF;
* notes are pop-up notes (``epub:type="noteref"`` / ``"footnote"``) with
  the numbers the source printed, collected at the end of the chapter that
  cites them first, and their number leads back to the place;
* verse keeps its lines, stanzas and its source flush right; tables keep
  their head; images and a title image (as the cover) go along.

Built from the same model as the PDF settings (``document_model`` with
``flow``), with the standard library only: no Calibre, no PyMuPDF.
"""
from __future__ import annotations

import hashlib
import html
import re
import shutil
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from scriptor.typeset import colophon
from scriptor.typeset.model import document_model

CSS = """\
body { font-family: serif; line-height: 1.45; margin: 0 4%; hyphens: auto; -epub-hyphens: auto; }
h1, h2, h3, h4, h5, h6 { hyphens: manual; -epub-hyphens: manual; line-height: 1.25; page-break-after: avoid; }
h1 { font-size: 1.4em; margin: 1.5em 0 1em; }
h2 { font-size: 1em; font-style: italic; font-weight: normal; margin: 1.4em 0 0.6em; }
h3, h4, h5, h6 { font-size: 1em; font-variant: small-caps; font-weight: normal; margin: 1.2em 0 0.5em; }
p { margin: 0; text-indent: 1.2em; text-align: justify; }
p.entry { text-indent: -1.5em; padding-left: 1.5em; }
p.first, h1 + p, h2 + p, h3 + p, h4 + p, blockquote + p, table + p, ul + p, figure + p { text-indent: 0; }
.pg { font-size: 0.7em; color: #6e6e6e; font-style: normal; font-weight: normal; }
sup.ref { font-size: 0.7em; line-height: 0; }
sup.ref a, aside a { text-decoration: none; }
blockquote { margin: 0.8em 1.5em 0.8em 1.5em; font-size: 0.95em; }
blockquote p { text-indent: 0; }
blockquote.verse p { text-align: left; padding-left: 1.2em; text-indent: -1.2em; }
blockquote.verse p.stanza { margin-top: 0.6em; }
blockquote p.attribution { text-align: right; padding-left: 0; text-indent: 0; margin-top: 0.2em; }
ul { margin: 0.6em 0; padding-left: 1.4em; }
table { border-collapse: collapse; margin: 0.8em auto; font-size: 0.9em; }
th, td { border: 1px solid #777; padding: 0.15em 0.4em; text-align: left; vertical-align: top; }
th { font-weight: bold; }
figure { margin: 1em 0; text-align: center; }
figure img { max-width: 100%; max-height: 95vh; }
aside.fn { font-size: 0.85em; margin: 0.3em 0; }
aside.fn p { text-indent: 0; text-align: left; }
section.notes { margin-top: 2em; border-top: 1px solid #aaa; padding-top: 0.6em; }
.titlepage { text-align: center; margin-top: 20%; }
.titlepage p { text-indent: 0; text-align: center; }
.titlepage .author { font-size: 1.2em; }
.titlepage .title { font-size: 1.6em; font-weight: bold; margin: 0.8em 0; }
.titlepage .subtitle { font-size: 1.15em; margin: 0.5em 0; }
.frontpage p { text-indent: 0; margin-bottom: 0.6em; }
.imprint p, .provenance { text-indent: 0; text-align: left; font-size: 0.85em; margin-bottom: 0.5em; }
.dedication { margin-top: 25%; }
.dedication p { text-indent: 0; text-align: center; }
nav ol { list-style: none; padding-left: 1em; }
nav li { margin: 0.2em 0; }
"""

LABELS = {
    "de": {"contents": "Inhalt", "notes": "Anmerkungen", "pages": "Seiten des Originals",
           "title": "Titel", "start": "Textbeginn"},
    "en": {"contents": "Contents", "notes": "Notes", "pages": "Pages of the original",
           "title": "Title", "start": "Start of text"},
}


@dataclass
class EpubReport:
    out: Path
    chapters: int = 0
    pages: int = 0
    notes: int = 0
    images: int = 0
    missing_images: list[str] = field(default_factory=list)
    note_style: dict | None = None
    note_form: dict | None = None

    def text(self) -> str:
        lines = [f"Written: {self.out}",
                 f"EPUB 3: {self.chapters} chapters, {self.pages} pages of the original in the page list, "
                 f"{self.notes} notes as pop-ups, {self.images} images"]
        if self.missing_images:
            lines.append("Images not found (left out): " + ", ".join(self.missing_images))
        from scriptor.notestyle import report, report_form

        return "\n".join(lines + report(self.note_style) + report_form(self.note_form))


def _e(s: str) -> str:
    return html.escape(s, quote=True)


def _slug(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-") or "x"


class _Writer:
    """Turns the model's blocks into XHTML chapters."""

    def __init__(self, model: dict):
        self.model = model
        self.notes = model["notes"]
        self.chapters: list[dict] = []
        self.pages: list[tuple[str, str, str]] = []  # (label, file, id)
        self.page_ids: dict[str, int] = {}
        self.note_home: dict[str, str] = {}  # note id -> file of its aside
        self.cited: set[str] = set()
        self.images: list[tuple[str, Path]] = []  # (href, source path)
        self.heads: list[tuple[int, str, str, str]] = []  # (depth, text, file, id)
        self.cur: dict | None = None

    # chapters ---------------------------------------------------------------
    def open(self, kind: str = "body") -> None:
        n = len(self.chapters) + 1
        self.cur = {"file": f"c{n:03d}.xhtml", "html": [], "notes": [], "kind": kind}
        self.chapters.append(self.cur)

    def emit(self, s: str) -> None:
        if self.cur is None:
            self.open()
        self.cur["html"].append(s)

    # runs ---------------------------------------------------------------------
    def runs(self, rs: list[dict], in_note: bool = False) -> str:
        out = []
        for r in rs:
            t = r["t"]
            if t == "text":
                s = _e(r["s"])
                if "lang" in r:
                    s = f'<span lang="{_e(r["lang"])}" xml:lang="{_e(r["lang"])}">{s}</span>'
                if r.get("i"):
                    s = f"<i>{s}</i>"
                if r.get("b"):
                    s = f"<b>{s}</b>"
                out.append(s)
            elif t == "br":
                out.append("<br/>")
            elif t == "page":
                out.append(self.page(r["label"]))
            elif t == "note" and not in_note:
                out.append(self.noteref(str(r["id"])))
        return "".join(out)

    def page(self, label: str) -> str:
        k = self.page_ids.get(label, 0) + 1
        self.page_ids[label] = k
        pid = f"pg-{_slug(label)}" + (f"-{k}" if k > 1 else "")
        if self.cur is None:
            self.open()
        self.pages.append((label, self.cur["file"], pid))
        return (f'<span epub:type="pagebreak" role="doc-pagebreak" id="{pid}" '
                f'aria-label="{_e(label)}" title="{_e(label)}"></span>'
                f'<span class="pg">[{_e(label)}]</span> ')

    def noteref(self, nid: str) -> str:
        n = self.notes.get(nid)
        if n is None:
            return f'<sup class="ref">{_e(nid)}</sup>'
        if self.cur is None:
            self.open()
        first = nid not in self.cited
        if first:
            self.cited.add(nid)
            self.note_home[nid] = self.cur["file"]
            self.cur["notes"].append(nid)
        href = ("" if self.note_home[nid] == self.cur["file"] else self.note_home[nid]) + f"#fn-{nid}"
        rid = f' id="fnref-{nid}"' if first else ""
        return (f'<sup class="ref"><a epub:type="noteref" role="doc-noteref"{rid} '
                f'href="{href}">{_e(n["printed"])}</a></sup>')

    # blocks -------------------------------------------------------------------
    def heading(self, b: dict) -> None:
        depth = min(max(b["depth"], 1), 6)
        if depth == 1 and self.cur is not None and self.cur["html"]:
            self.open()
        hid = f"h{len(self.heads) + 1}"
        text = "".join(r.get("s", "") for r in b["runs"] if r["t"] == "text").strip()
        if self.cur is None:
            self.open()
        if b.get("outlined", True):
            self.heads.append((depth, text, self.cur["file"], hid))
        self.emit(f'<h{depth} id="{hid}">{self.runs(b["runs"])}</h{depth}>')

    def blocks(self, blocks: list[dict]) -> None:
        quote: list[str] = []
        verse = False

        def close_quote() -> None:
            nonlocal quote
            if quote:
                cls = ' class="verse"' if verse else ""
                self.emit(f"<blockquote{cls}>" + "".join(quote) + "</blockquote>")
                quote = []

        items: list[str] = []

        def close_items() -> None:
            nonlocal items
            if items:
                self.emit("<ul>" + "".join(items) + "</ul>")
                items = []

        first_para = True
        for b in blocks:
            t = b["t"]
            if t not in ("quote", "attribution"):
                close_quote()
            if t != "item":
                close_items()
            if t in ("body", "break"):
                if self.cur is not None and self.cur["html"]:
                    self.open()
                first_para = True
            elif t == "heading":
                self.heading(b)
                first_para = True
            elif t == "para":
                cls = (' class="entry"' if b.get("entry") else
                       ' class="first"' if first_para or b.get("cont") else "")
                self.emit(f"<p{cls}>{self.runs(b['runs'])}</p>")
                first_para = False
            elif t == "quote":
                if not quote:
                    verse = bool(b.get("verse"))
                cls = ""
                if b.get("verse") and b.get("gap") == "stanza":
                    cls = ' class="stanza"'
                quote.append(f"<p{cls}>{self.runs(b['runs'])}</p>")
            elif t == "section":
                mark = self.model["meta"].get("section_mark", "*  *  *") if self.model["meta"].get("section_break") != "blank" else "\u00a0"
                self.emit(f'<p class="section-break" style="text-align:center;text-indent:0;margin:1em 0">{html.escape(mark)}</p>')
                first_para = True
            elif t == "attribution":
                quote.append(f'<p class="attribution">{self.runs(b["runs"])}</p>')
            elif t == "item":
                pad = f' style="margin-left:{1.2 * b.get("level", 0):.1f}em"' if b.get("level") else ""
                items.append(f"<li{pad}>{self.runs(b['runs'])}</li>")
            elif t == "table":
                self.table(b)
            elif t in ("image", "titleimage"):
                self.image(b)
            elif t == "dedication":
                if self.cur is not None and self.cur["html"]:
                    self.open("front")
                paras = "".join(f"<p>{self.runs(p)}</p>" for p in b["paras"])
                self.emit(f'<section class="dedication">{paras}</section>')
                self.open()
            elif t == "endnote":  # not in a flowing model; kept for safety
                self.emit(f"<p>{self.runs(self.notes[str(b['id'])]['runs'], in_note=True)}</p>")
            # "toc" and "page" blocks: the nav and the page runs stand for them
        close_quote()
        close_items()

    def table(self, b: dict) -> None:
        head = b.get("head", 0)
        rows = []
        for i, row in enumerate(b["rows"]):
            tag = "th" if i < head else "td"
            cells = "".join(f"<{tag}>{self.runs(c)}</{tag}>" for c in row)
            rows.append(f"<tr>{cells}</tr>")
        thead = f"<thead>{''.join(rows[:head])}</thead>" if head else ""
        self.emit(f"<table>{thead}<tbody>{''.join(rows[head:])}</tbody></table>")

    def image(self, b: dict) -> None:
        path = b.get("path")
        if not path:
            return
        src = Path(path)
        href = f"img/{len(self.images) + 1:03d}{src.suffix.lower()}"
        self.images.append((href, src))
        alt = _e(b.get("alt") or "")
        self.emit(f'<figure><img src="{href}" alt="{alt}"/></figure>')

    # notes at the end of their chapter ----------------------------------------
    def note_sections(self, lang: str) -> None:
        word = LABELS.get(lang, LABELS["en"])["notes"]
        for ch in self.chapters:
            if not ch["notes"]:
                continue
            asides = []
            for nid in ch["notes"]:
                n = self.notes[nid]
                asides.append(
                    f'<aside epub:type="footnote" role="doc-footnote" class="fn" id="fn-{nid}">'
                    f'<p><a href="#fnref-{nid}" role="doc-backlink">{_e(n["printed"])}</a> '
                    f'{self.runs(n["runs"], in_note=True)}</p></aside>')
            ch["html"].append(f'<section class="notes" epub:type="footnotes" aria-label="{_e(word)}">'
                              + "".join(asides) + "</section>")


def _page(title: str, lang: str, body: str) -> str:
    return ("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<!DOCTYPE html>\n"
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'lang="{lang}" xml:lang="{lang}">\n<head><meta charset="utf-8"/><title>{_e(title)}</title>'
            '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
            f"<body>{body}</body>\n</html>\n")


def write_epub(master: str | Path, out: str | Path, *, lang: str | None = None,
               cover: str | Path | None = None, note_style: str = "auto",
               enrichments: str = "notes", note_form: str = "auto",
               colophon_note: str = "") -> EpubReport:
    """Write ``master`` as an EPUB 3 at ``out`` (see module doc).

    ``cover``, an image such as a library's cover.jpg, becomes the book's
    cover; without it the title image is the cover, if the master has one.
    ``colophon_note`` is added to the colophon behind the citation.
    """
    master, out = Path(master), Path(out)
    cover = Path(cover) if cover and Path(cover).is_file() else None
    model = document_model(master, flow=True, note_style=note_style, lang=lang, enrichments=enrichments,
                           note_form=note_form, colophon_note=colophon_note)
    meta = model["meta"]
    lang = (lang or meta["lang"] or "de").split("-")[0]
    words = LABELS.get(lang, LABELS["en"])
    w = _Writer(model)

    # the title page: the source's title image, or title, author and source
    blocks = model["blocks"]
    titleimage = next((b for b in blocks if b["t"] == "titleimage"), None)
    w.open("front")
    if titleimage and titleimage.get("path"):
        w.image(titleimage)
        w.open("front")
    cited = colophon.citation(model["meta"].get("original"), lang)
    cited = f'<p class="provenance">{_e(cited)}</p>' if cited else ""
    added = "".join(f'<p class="provenance">{w.runs(p)}</p>' for p in model["colophon_note"])
    provenance = f'{cited}{added}<p class="provenance">{_e(colophon.epub(model, lang))}</p>'
    # The source's own front matter, page by page (model._source_front); its
    # title page, where it has one, stands for the one set from the metadata.
    front_pages = model.get("front_pages") or []
    source_title = any(fp["kind"] == "title" for fp in front_pages)
    title_file = None
    if not source_title:
        parts = []
        if meta["author"]:
            parts.append(f'<p class="author">{_e(meta["author"])}</p>')
        parts.append(f'<p class="title">{_e(meta["title"])}</p>')
        if meta.get("published_in"):
            parts.append(f"<p><i>{_e(meta['published_in'])}</i></p>")
        w.emit(f'<section class="titlepage" epub:type="titlepage">{"".join(parts)}</section>')
        title_file = w.cur["file"]
        imprint = "".join(f"<p>{w.runs(p)}</p>" for p in model.get("imprint", []))
        w.open("front")
        w.emit(f'<section class="imprint">{imprint}{provenance}</section>')
        w.open("front")
    for k, fp in enumerate(front_pages):
        if w.cur["html"]:
            w.open("front")
        html = []
        for b in fp["blocks"]:
            if b["t"] == "heading":
                cls = "title" if b["depth"] == 1 else "subtitle"
                html.append(f'<p class="{cls}">{w.runs(b["runs"])}</p>')
            elif b["t"] == "image":
                w.emit("".join(html))
                html = []
                w.image(b)
            elif b.get("runs") is not None:
                html.append(f"<p>{w.runs(b['runs'])}</p>")
        kind = fp["kind"]
        if kind == "title":
            w.emit(f'<section class="titlepage" epub:type="titlepage">{"".join(html)}</section>')
            title_file = w.cur["file"]
            following = front_pages[k + 1] if k + 1 < len(front_pages) else None
            if not following or following["kind"] != "imprint":
                w.open("front")
                w.emit(f'<section class="imprint">{provenance}</section>')
        elif kind == "imprint":
            w.emit(f'<section class="imprint">{"".join(html)}{provenance}</section>')
        elif kind == "short":
            w.emit(f'<section class="dedication">{"".join(html)}</section>')
        else:
            w.emit(f'<section class="frontpage">{"".join(html)}</section>')
    if front_pages:
        w.open("front")
    toc_file = w.cur["file"]
    toc_at = len(w.chapters) - 1
    w.open()
    body_at = None
    rest = [b for b in blocks if b["t"] != "titleimage"]
    i_body = next((k for k, b in enumerate(rest) if b["t"] == "body"), 0)
    w.blocks(rest[:i_body])
    w.open()
    body_at = w.cur["file"]
    w.blocks(rest[i_body:])
    w.note_sections(lang)
    chapters = [c for c in w.chapters if c["html"] or c["file"] == toc_file]

    # the contents as a page of the book, and the nav for the reading device
    def toc_list(depth_max: int, nav: bool) -> str:
        out, stack = [], []
        for depth, text, file, hid in w.heads:
            if depth > depth_max:
                continue
            while stack and stack[-1] > depth:
                out.append("</li></ol>")
                stack.pop()
            if stack and stack[-1] == depth:
                out.append("</li>")
            elif not stack or stack[-1] < depth:
                out.append("<ol>")
                stack.append(depth)
            out.append(f'<li><a href="{file}#{hid}">{_e(text) or "…"}</a>')
        while stack:
            out.append("</li></ol>")
            stack.pop()
        return "".join(out)

    w.chapters[toc_at]["html"] = [f'<nav class="contents"><h1>{_e(words["contents"])}</h1>'
                                  f"{toc_list(2, False)}</nav>"]
    page_list = "".join(f'<li><a href="{f}#{pid}">{_e(label)}</a></li>' for label, f, pid in w.pages)
    nav = _page(words["contents"], lang,
                f'<nav epub:type="toc" id="toc"><h1>{_e(words["contents"])}</h1>{toc_list(3, True)}</nav>'
                f'<nav epub:type="page-list" id="page-list" hidden=""><h1>{_e(words["pages"])}</h1>'
                f"<ol>{page_list}</ol></nav>"
                f'<nav epub:type="landmarks" id="landmarks" hidden=""><ol>'
                f'<li><a epub:type="titlepage" href="{title_file}">{_e(words["title"])}</a></li>'
                f'<li><a epub:type="toc" href="{toc_file}">{_e(words["contents"])}</a></li>'
                f'<li><a epub:type="bodymatter" href="{body_at}">{_e(words["start"])}</a></li>'
                "</ol></nav>")

    ident = "urn:uuid:" + str(uuid.UUID(hashlib.md5(
        (meta["master"] + meta["title"]).encode("utf-8")).hexdigest()))
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
             ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}
    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="css" href="style.css" media-type="text/css"/>']
    spine = []
    for k, c in enumerate(chapters):
        manifest.append(f'<item id="c{k}" href="{c["file"]}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="c{k}"/>')
    images = list(w.images)
    if cover:
        images.append((f"img/cover{cover.suffix.lower()}", cover))
    for k, (href, src) in enumerate(images):
        is_cover = (k == len(images) - 1) if cover else (titleimage and k == 0 and titleimage.get("path"))
        prop = ' properties="cover-image"' if is_cover else ""
        manifest.append(f'<item id="img{k}" href="{href}" '
                        f'media-type="{media.get(src.suffix.lower(), "image/jpeg")}"{prop}/>')
    creator = f"<dc:creator>{_e(meta['author'])}</dc:creator>" if meta["author"] else ""
    source = f"<dc:source>{_e(meta['published_in'])}</dc:source>" if meta.get("published_in") else ""
    opf = ("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n"
           '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" '
           f'xml:lang="{lang}">\n<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           f'<dc:identifier id="uid">{ident}</dc:identifier><dc:title>{_e(meta["title"])}</dc:title>'
           f"{creator}<dc:language>{lang}</dc:language>{source}"
           f'<meta property="dcterms:modified">{modified}</meta>'
           f'<meta name="generator" content="Scriptor"/></metadata>\n'
           f"<manifest>{''.join(manifest)}</manifest>\n<spine>{''.join(spine)}</spine>\n</package>\n")
    container = ('<?xml version="1.0" encoding="utf-8"?>\n'
                 '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" '
                 'media-type="application/oebps-package+xml"/></rootfiles></container>\n')

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", CSS, compress_type=zipfile.ZIP_DEFLATED)
        for c in chapters:
            z.writestr(f"OEBPS/{c['file']}", _page(meta["title"], lang, "".join(c["html"])),
                       compress_type=zipfile.ZIP_DEFLATED)
        for href, src in images:
            with z.open(f"OEBPS/{href}", "w") as fh, open(src, "rb") as fs:
                shutil.copyfileobj(fs, fh)
    return EpubReport(out=out, chapters=len(chapters), pages=len(w.pages),
                      notes=len(w.cited), images=len(w.images),
                      missing_images=model["missing_images"],
                      note_style=model["meta"].get("note_style"),
                      note_form=model["meta"].get("note_form"))


def main(src: Path, out: Path | None, lang: str | None, note_style: str = "auto",
         enrichments: str = "notes", note_form: str = "auto", colophon_note: str = "") -> int:
    out = out or Path.cwd() / f"{src.stem}.epub"
    print(write_epub(src, out, lang=lang, note_style=note_style, enrichments=enrichments,
                     note_form=note_form, colophon_note=colophon_note).text())
    return 0
