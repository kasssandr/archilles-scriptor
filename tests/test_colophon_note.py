"""A note added to the colophon: behind the citation, in a PDF, an EPUB and a Word document."""
import subprocess
import sys
import zipfile

import pytest

from scriptor.typeset.docx import write_docx
from scriptor.typeset.epub import write_epub
from scriptor.typeset.model import note_paragraphs

HEAD = ('---\nformat_version: 0.8.0\ntitle: "Heimkehr"\noriginal_title: "De reditu suo"\n'
        'author: "Rutilius Namatianus"\nlanguage: "de"\noriginal_language: "la"\n---\n\n')
BODY = "# Heimkehr\n\n[p. 1]\n\nText.\n"
NOTE = ("Zusätzlich ist die gereimte Übersetzung dokumentiert.\n"
        "Übersetzer: Alfred von Reumont\n"
        "Titel: *Des Claudius Rutilius Namatianus Heimkehr* (Berlin 1872)\n\n"
        "Ein zweiter Absatz.\n")


def _master(tmp_path):
    master = tmp_path / "book.md"
    master.write_text(HEAD + BODY, encoding="utf-8")
    return master


def _text(runs):
    return "".join(r["s"] if r["t"] == "text" else "|" for r in runs)


def test_a_line_break_stays_one_and_a_blank_line_divides_paragraphs():
    paras = note_paragraphs(NOTE)
    assert len(paras) == 2
    assert _text(paras[0]) == ("Zusätzlich ist die gereimte Übersetzung dokumentiert.|"
                               "Übersetzer: Alfred von Reumont|"
                               "Titel: Des Claudius Rutilius Namatianus Heimkehr (Berlin 1872)")
    assert any(r.get("i") and r["s"].startswith("Des Claudius") for r in paras[0])
    assert note_paragraphs("") == [] and note_paragraphs(" \n\n ") == []


def test_the_epub_sets_the_note_between_citation_and_provenance(tmp_path):
    out = tmp_path / "book.epub"
    write_epub(_master(tmp_path), out, colophon_note=NOTE)
    html = "".join(zipfile.ZipFile(out).read(n).decode("utf-8")
                   for n in zipfile.ZipFile(out).namelist() if n.endswith(".xhtml"))
    cited, note, made = (html.index("Original: "), html.index("Übersetzer: Alfred"),
                         html.index("Neusatz als EPUB"))
    assert cited < note < made
    assert "<i>Des Claudius Rutilius Namatianus Heimkehr</i>" in html
    assert "Alfred von Reumont<br/>Titel" in html


def test_the_word_document_sets_the_note_in_the_colophon(tmp_path):
    out = tmp_path / "book.docx"
    write_docx(_master(tmp_path), out, colophon_note=NOTE)
    doc = zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")
    assert doc.index("Original: ") < doc.index("Übersetzer: Alfred") < doc.index("Neusatz als Word")
    assert "Ein zweiter Absatz." in doc


def test_without_a_note_the_colophon_is_as_before(tmp_path):
    out = tmp_path / "book.docx"
    write_docx(_master(tmp_path), out)
    assert "Übersetzer" not in zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")


def test_the_pdf_sets_the_note_from_the_command_line(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    note = tmp_path / "note.txt"
    note.write_text(NOTE, encoding="utf-8")
    out = tmp_path / "book.pdf"
    subprocess.run([sys.executable, "-m", "scriptor", "typeset", str(_master(tmp_path)), "--flow",
                    "--out", str(out), "--colophon-note", str(note)], check=True, capture_output=True)
    verso = " ".join(pypdf.PdfReader(str(out)).pages[1].extract_text().split())
    assert verso.index("Original: ") < verso.index("Übersetzer: Alfred") < verso.index("Neusatz")
