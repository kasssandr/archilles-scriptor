"""A visible text layer with an invisible OCR layer over it is reported, not decided.

A digitisation service may lay a Tesseract pass (render mode 3) over a page that
already carries visible text; both are read and every line stands twice. Which
layer is the good one differs from volume to volume, so the extractor only says so.
"""

import pymupdf

from scriptor.extract import pymupdf_backend


def _page(invisible_over_visible: bool, lines: int = 14):
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=500)
    for i in range(lines):
        y = 40 + 25 * i
        page.insert_text((20, y), f"line {i} of the printed text", fontsize=9)
        if invisible_over_visible:
            page.insert_text((20, y), f"Iine {i} of the prlnted text", fontsize=9, render_mode=3)
    return doc, page


def test_two_layers_at_one_place_are_reported():
    doc, page = _page(True)
    doubled: list[int] = []
    pymupdf_backend.read_page(page, 7, doubled=doubled)
    assert doubled == [7]
    doc.close()


def test_a_single_layer_is_not_reported():
    doc, page = _page(False)
    doubled: list[int] = []
    pymupdf_backend.read_page(page, 7, doubled=doubled)
    assert doubled == []
    doc.close()


def test_an_invisible_layer_alone_is_not_reported():
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=500)
    for i in range(14):
        page.insert_text((20, 40 + 25 * i), f"scan line {i}", fontsize=9, render_mode=3)
    doubled: list[int] = []
    pymupdf_backend.read_page(page, 1, doubled=doubled)
    assert doubled == []
    doc.close()
