"""The page-image reader: Tesseract over the rendered page, as a page model.

The pymupdf backend reads the text layer a PDF carries. This one reads what the
page *shows*: it renders the page and hands the picture to Tesseract. Two kinds
of caller need that.

* A scan without a text layer has nothing else to offer (``extract``).
* A page whose layer is there but wrong -- a contents page in a font without a
  Unicode map, a footnote number the digitiser read as ``®`` -- needs a second
  reading of single pages, as a witness beside the layer (``read_page``).

The contract is the one in ``page.py``: measured facts, no judgement. Lines come
in Tesseract's own grouping and order, unsorted; whether a line is a heading or a
note is decided in reflow code.

How the measurements are taken was settled on three scanned volumes (Naht M5,
September 2026):

* The size of every word is the ``x_size`` of its line, not the height of its
  word box. A word box measures the word's shape -- "man" has no ascender,
  "Hoffnung" has both -- and scatters by a quarter within one paragraph, more
  than the small-type threshold it is meant to serve.
* ``baseline`` is the bottom of the line box. Tesseract's fitted baseline showed
  no directed gain.
* Lines are read from ``ocr_line``, ``ocr_header``, ``ocr_caption`` and
  ``ocr_textfloat``. A parser that knows only the first loses text.
* Tesseract reports no bold and no italic. The spans say so by saying nothing.
* A language that is not installed is dropped by Tesseract without a word. Here
  it is an error: never guess silently.

Glyphs (one box per character) are optional. They are what a raised note number
looks like when the engine misreads it: a small mark above the line, whatever
character it was read as.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pymupdf

from scriptor.page import Box, Glyph, Line, SourcePage, Span, dumps

DPI = 300

# Where the Windows installers put it, when it is not on PATH.
_WINDOWS_PLACES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe",
)

_LINE_CLASSES = {"ocr_line", "ocr_header", "ocr_caption", "ocr_textfloat"}
_BBOX_RE = re.compile(r"\b(?:x_)?bboxe?s? (\d+) (\d+) (\d+) (\d+)")
_X_SIZE_RE = re.compile(r"\bx_size ([\d.]+)")
_WCONF_RE = re.compile(r"\bx_wconf (\d+)")
_XCONF_RE = re.compile(r"\bx_conf ([\d.]+)")


class OcrUnavailable(RuntimeError):
    """Tesseract, or a language it was asked for, is not installed."""


def find_tesseract() -> str | None:
    """The Tesseract executable: ``SCRIPTOR_TESSERACT``, then PATH, then the
    places the Windows installers use."""
    named = os.environ.get("SCRIPTOR_TESSERACT")
    if named:
        return named if Path(named).is_file() else None
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    for place in _WINDOWS_PLACES:
        if place.is_file():
            return str(place)
    return None


def installed_languages(exe: str) -> set[str]:
    result = subprocess.run([exe, "--list-langs"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    # The first line is a header ("List of available languages in ...").
    return {ln.strip() for ln in result.stdout.splitlines()[1:] if ln.strip()}


def require(lang: str) -> str:
    """The executable, once it is certain that every language in ``lang``
    ("deu+lat") is installed. Raises ``OcrUnavailable`` otherwise."""
    exe = find_tesseract()
    if exe is None:
        raise OcrUnavailable(
            "Tesseract is not installed (or not on PATH; SCRIPTOR_TESSERACT may name it)."
        )
    missing = [code for code in lang.split("+") if code not in installed_languages(exe)]
    if missing:
        raise OcrUnavailable(
            f"Tesseract has no model for {', '.join(missing)}; it would read the page "
            f"without it and say nothing. Install the language data first."
        )
    return exe


# ----------------------------------------------------------------------
# hOCR -> lines
# ----------------------------------------------------------------------

class _Hocr(HTMLParser):
    """Collects lines -> words -> characters, with their raw titles."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[dict] = []
        self._open: list[str] = []
        self._word: dict | None = None
        self._char: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "")
        title = a.get("title", "")
        self._open.append(cls)
        if cls in _LINE_CLASSES:
            self.lines.append({"title": title, "words": []})
        elif cls == "ocrx_word" and self.lines:
            self._word = {"title": title, "text": "", "chars": []}
            self.lines[-1]["words"].append(self._word)
        elif cls == "ocrx_cinfo" and self._word is not None:
            self._char = {"title": title, "text": ""}
            self._word["chars"].append(self._char)

    def handle_endtag(self, tag):
        if not self._open:
            return
        cls = self._open.pop()
        if cls == "ocrx_cinfo":
            self._char = None
        elif cls == "ocrx_word":
            self._word = None

    def handle_data(self, data):
        if self._char is not None:
            self._char["text"] += data
        elif self._word is not None:
            self._word["text"] += data


def _box(title: str, scale: float) -> Box | None:
    m = _BBOX_RE.search(title)
    if not m:
        return None
    x0, y0, x1, y1 = (int(v) * scale for v in m.groups())
    return Box(round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2))


def parse_hocr(hocr: str, dpi: int = DPI, *, glyphs: bool = False) -> list[Line]:
    """Tesseract's hOCR as page-model lines, in PDF points.

    With ``glyphs``, each line carries its characters' boxes -- present only if
    Tesseract was asked for them (``hocr_char_boxes``).
    """
    scale = 72.0 / dpi
    parser = _Hocr()
    parser.feed(hocr)
    lines: list[Line] = []
    for raw in parser.lines:
        size_m = _X_SIZE_RE.search(raw["title"])
        size = round(float(size_m.group(1)) * scale, 2) if size_m else None
        words = []
        for w in raw["words"]:
            text = w["text"].strip() or "".join(c["text"] for c in w["chars"]).strip()
            if text:
                words.append((text, w))
        if not words:
            continue
        spans = [
            Span(text=text + (" " if i < len(words) - 1 else ""),
                 box=_box(w["title"], scale), size=size)
            for i, (text, w) in enumerate(words)
        ]
        confs = [int(m.group(1)) for _t, w in words if (m := _WCONF_RE.search(w["title"]))]
        box = _box(raw["title"], scale)
        line_glyphs = None
        if glyphs:
            line_glyphs = []
            for _t, w in words:
                for c in w["chars"]:
                    cbox = _box(c["title"], scale)
                    conf = _XCONF_RE.search(c["title"])
                    if cbox is not None and c["text"]:
                        line_glyphs.append(Glyph(
                            char=c["text"], box=cbox,
                            confidence=round(float(conf.group(1)) / 100, 3) if conf else None,
                        ))
        lines.append(Line(
            spans=spans,
            box=box,
            baseline=box.y1 if box is not None else None,
            confidence=round(sum(confs) / len(confs) / 100, 3) if confs else None,
            glyphs=line_glyphs,
        ))
    return lines


# ----------------------------------------------------------------------
# Reading pages
# ----------------------------------------------------------------------

def ocr_image(png: Path, *, lang: str, dpi: int = DPI, glyphs: bool = False,
              exe: str | None = None) -> str:
    """Tesseract's hOCR for one image. ``--dpi`` is passed because the image
    alone does not carry it, and Tesseract would guess."""
    exe = exe or require(lang)
    cmd = [exe, str(png), "stdout", "-l", lang, "--dpi", str(dpi)]
    if glyphs:
        cmd += ["-c", "hocr_char_boxes=1"]
    cmd.append("hocr")
    result = subprocess.run(cmd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise OcrUnavailable(f"Tesseract failed: {result.stderr.strip()[:300]}")
    return result.stdout


def read_page(page: pymupdf.Page, index: int, *, lang: str, dpi: int = DPI,
              glyphs: bool = False, exe: str | None = None) -> SourcePage:
    """One page as it is printed: rendered, read, measured.

    ``index`` is the physical page, 1-based, as in every page model.
    """
    exe = exe or require(lang)
    with tempfile.TemporaryDirectory(prefix="scriptor-ocr-") as tmp:
        png = Path(tmp) / "page.png"
        page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).save(png)
        hocr = ocr_image(png, lang=lang, dpi=dpi, glyphs=glyphs, exe=exe)
    return SourcePage(
        index=index,
        lines=parse_hocr(hocr, dpi, glyphs=glyphs),
        width=round(page.rect.width, 2),
        height=round(page.rect.height, 2),
        source=f"tesseract-{lang}",
    )


def extract(pdf_path: str | Path, out_dir: str | Path, *, lang: str, dpi: int = DPI,
            glyphs: bool = False) -> list[Path]:
    """Every page of ``pdf_path`` read from its image, one JSON file per page,
    named as the pymupdf backend names them, so the reflow ingests either."""
    from scriptor.reflow.outline import OutlineEntry, save_outline

    exe = require(lang)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with pymupdf.open(pdf_path) as doc:
        # The catalogue's outline is a fact of the file, whatever reads the page.
        save_outline(
            [OutlineEntry(level=level, title=title.strip(), page=page)
             for level, title, page in doc.get_toc() if page >= 1],
            out_dir,
        )
        for index, page in enumerate(doc, start=1):
            source_page = read_page(page, index, lang=lang, dpi=dpi, glyphs=glyphs, exe=exe)
            path = out_dir / f"{index:08d}.json"
            path.write_text(dumps(source_page), encoding="utf-8")
            written.append(path)
            print(f"\rOCR {index}/{len(doc)}", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    return written
