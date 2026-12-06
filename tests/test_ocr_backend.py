"""The page-image reader: Tesseract's hOCR as a page model.

The parser is tested on a fixed hOCR text, so it runs without Tesseract. The
end-to-end tests render a page and read it; they skip where Tesseract or its
English model is missing.
"""

import pymupdf
import pytest

from scriptor.extract import ocr_backend
from scriptor.page import loads

# Trimmed from a real Tesseract 5.5 run (After Rome's Fall, p. 188), 300 dpi.
HOCR = """<?xml version="1.0" encoding="UTF-8"?>
<html><body>
<div class='ocr_page' id='page_1' title='bbox 0 0 1626 2499'>
 <div class='ocr_carea'><p class='ocr_par'>
  <span class='ocr_header' id='line_1_1' title="bbox 156 152 518 182; baseline 0 0; x_size 35.37; x_descenders 5.37; x_ascenders 9">
   <span class='ocrx_word' title='bbox 156 152 212 182; x_wconf 88'>188</span>
  </span>
 </p></div>
 <div class='ocr_carea'><p class='ocr_par'>
  <span class='ocr_line' id='line_1_2' title="bbox 152 463 600 511; baseline 0 -9; x_size 29.5; x_descenders 7; x_ascenders 8">
   <span class='ocrx_word' title='bbox 152 472 225 501; x_wconf 96'>
    <span class='ocrx_cinfo' title='x_bboxes 152 472 171 501; x_conf 99.5'>b</span>
    <span class='ocrx_cinfo' title='x_bboxes 166 472 186 501; x_conf 99.1'>a</span>
    <span class='ocrx_cinfo' title='x_bboxes 173 481 205 501; x_conf 98.7'>r</span>
    <span class='ocrx_cinfo' title='x_bboxes 205 472 225 501; x_conf 99.0'>d</span>
   </span>
   <span class='ocrx_word' title='bbox 240 463 379 506; x_wconf 70'>
    <span class='ocrx_cinfo' title='x_bboxes 240 481 253 501; x_conf 99'>r</span>
    <span class='ocrx_cinfo' title='x_bboxes 254 481 271 502; x_conf 99'>e</span>
    <span class='ocrx_cinfo' title='x_bboxes 273 481 291 502; x_conf 99'>a</span>
    <span class='ocrx_cinfo' title='x_bboxes 291 471 300 501; x_conf 99'>l</span>
    <span class='ocrx_cinfo' title='x_bboxes 303 480 334 501; x_conf 99'>m</span>
    <span class='ocrx_cinfo' title='x_bboxes 337 496 343 506; x_conf 95'>,</span>
    <span class='ocrx_cinfo' title='x_bboxes 346 463 361 487; x_conf 40.2'>&#174;</span>
    <span class='ocrx_cinfo' title='x_bboxes 363 463 379 487; x_conf 31'>&#176;</span>
   </span>
  </span>
 </p></div>
 <div class='ocr_carea'><p class='ocr_par'>
  <span class='ocr_textfloat' id='line_1_3' title="bbox 900 2300 1000 2330; baseline 0 0; x_size 20; x_descenders 4; x_ascenders 5">
   <span class='ocrx_word' title='bbox 900 2300 1000 2330; x_wconf 91'>Plate</span>
  </span>
  <span class='ocr_line' id='line_1_4' title="bbox 900 2400 1000 2430; x_size 20">
   <span class='ocrx_word' title='bbox 900 2400 1000 2430; x_wconf 10'> </span>
  </span>
 </p></div>
</div></body></html>
"""


def test_every_line_class_is_read_and_empty_lines_are_not():
    lines = ocr_backend.parse_hocr(HOCR)
    # header, line, textfloat; the line holding only a space is no line
    assert [ln.text for ln in lines] == ["188", "bard realm,®°", "Plate"]


def test_measurements_are_in_points_and_size_is_the_lines_x_size():
    line = ocr_backend.parse_hocr(HOCR)[1]
    scale = 72 / 300
    assert line.box.x0 == round(152 * scale, 2)
    assert line.baseline == line.box.y1 == round(511 * scale, 2)
    # x_size of the line, for every word -- never the word box height
    assert {s.size for s in line.spans} == {round(29.5 * scale, 2)}
    assert line.spans[0].box.y1 == round(501 * scale, 2)
    assert line.confidence == round((96 + 70) / 2 / 100, 3)
    assert not any(s.bold or s.italic for s in line.spans)


def test_glyphs_only_when_asked_for():
    assert ocr_backend.parse_hocr(HOCR)[1].glyphs is None
    glyphs = ocr_backend.parse_hocr(HOCR, glyphs=True)[1].glyphs
    assert "".join(g.char for g in glyphs) == "bardrealm,®°"
    raised = glyphs[-1]
    assert raised.char == "°" and raised.confidence == 0.31
    # the misread note number sits above the baseline of its line
    assert raised.box.y1 < glyphs[0].box.y1


def test_a_missing_language_is_an_error_not_a_silent_fallback(monkeypatch):
    monkeypatch.setattr(ocr_backend, "find_tesseract", lambda: "tesseract")
    monkeypatch.setattr(ocr_backend, "installed_languages", lambda exe: {"eng", "deu", "osd"})
    assert ocr_backend.require("deu+eng") == "tesseract"
    with pytest.raises(ocr_backend.OcrUnavailable, match="grc"):
        ocr_backend.require("deu+grc")


def test_no_tesseract_is_an_error(monkeypatch):
    monkeypatch.setattr(ocr_backend, "find_tesseract", lambda: None)
    with pytest.raises(ocr_backend.OcrUnavailable, match="not installed"):
        ocr_backend.require("eng")


def _has_english() -> bool:
    exe = ocr_backend.find_tesseract()
    return bool(exe) and "eng" in ocr_backend.installed_languages(exe)


needs_tesseract = pytest.mark.skipif(not _has_english(), reason="Tesseract with 'eng' not installed")

TEXT = [
    "The council met at Orleans in the year of the king's death,",
    "and its canons were read aloud to the assembled bishops.",
]


def _picture_pdf(path):
    """A page that is only a picture of its text: no text layer at all."""
    src = pymupdf.open()
    page = src.new_page(width=420, height=300)
    for i, line in enumerate(TEXT):
        page.insert_text((30, 60 + i * 22), line, fontsize=12)
    pix = page.get_pixmap(dpi=300)
    out = pymupdf.open()
    scan = out.new_page(width=420, height=300)
    scan.insert_image(scan.rect, pixmap=pix)
    out.save(path)


@needs_tesseract
def test_a_picture_page_is_read_into_a_page_model(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _picture_pdf(pdf)
    written = ocr_backend.extract(pdf, tmp_path / "pages", lang="eng")
    assert [p.name for p in written] == ["00000001.json"]
    page = loads(written[0].read_text(encoding="utf-8"))
    assert page.source == "tesseract-eng" and page.index == 1
    assert (page.width, page.height) == (420, 300)
    text = page.text
    assert "council met at Orleans" in text and "assembled bishops." in text
    first = page.lines[0]
    # set in 12 pt: the x_size of a 12 pt line is well under 12 and over 4
    assert 4 < first.spans[0].size < 12
    assert first.box.y0 < 60 < first.box.y1 + 1


@needs_tesseract
def test_glyphs_are_measured_inside_their_line(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _picture_pdf(pdf)
    with pymupdf.open(pdf) as doc:
        page = ocr_backend.read_page(doc[0], 1, lang="eng", glyphs=True)
    for line in page.lines:
        assert "".join(g.char for g in line.glyphs) == line.text.replace(" ", "")
        for g in line.glyphs:
            assert line.box.x0 - 1 <= g.box.x0 <= g.box.x1 <= line.box.x1 + 1
            assert line.box.y0 - 1 <= g.box.y0 <= g.box.y1 <= line.box.y1 + 1
