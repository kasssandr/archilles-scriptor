"""scriptor typeset: the master read into blocks and runs, and set as a PDF."""
import json

import pytest

from scriptor.typeset import _labels
from scriptor.typeset.model import document_model

HEAD = "---\nformat_version: {v}\nchunking_strategy: scientific\n{extra}---\n\n"


def _master(tmp_path, body, *, version="0.7.0", extra="", labels=None, notes=None):
    master = tmp_path / "book.md"
    master.write_text(HEAD.format(v=version, extra=extra) + body, encoding="utf-8")
    if labels is not None:
        pages = [{"pos": i + 1, "label": l, "source": "printed", "confidence": 1.0}
                 for i, l in enumerate(labels)]
        (tmp_path / "book.md.pagination.json").write_text(json.dumps(
            {"version": 1, "profile": {}, "segments": [], "pages": pages, "rejected": []}),
            encoding="utf-8")
    if notes is not None:
        (tmp_path / "book.md.notes.json").write_text(json.dumps(
            {"version": 1, "notes": [{"id": i, "number": n} for i, n in notes.items()]}),
            encoding="utf-8")
    return master


def _body(model):
    """The blocks after the front matter."""
    blocks = model["blocks"]
    start = next(i for i, b in enumerate(blocks) if b["t"] == "body")
    return blocks[start + 1:]


def _kinds(model, blocks=None):
    blocks = _body(model) if blocks is None else blocks
    return [(b["t"], b.get("label") or b.get("depth")) for b in blocks]


def _text(runs):
    return "".join(r.get("s", "") for r in runs)


# the blocks ---------------------------------------------------------------

def test_a_marker_on_a_line_of_its_own_is_a_page_and_the_heading_follows(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nText.\n\n[p. 2]\n\n# Kapitel\n\nWeiter.\n"))
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"),
                         ("heading", 1), ("para", None)]
    assert _body(m)[0]["first"] is True


def test_before_0_7_a_heading_in_front_of_the_marker_moves_behind_it(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1] Text.\n\n# Kapitel\n\n[p. 2] Weiter.\n",
                               version="0.6.0"))
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"),
                         ("heading", 1), ("para", None)]


def test_a_page_break_inside_a_paragraph_cuts_it_into_a_continuing_part(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nEin Satz läuft [p. 2] weiter.\n"))
    blocks = _body(m)
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"), ("para", None)]
    assert _text(blocks[1]["runs"]) == "Ein Satz läuft" and blocks[1]["cont"] is False
    assert _text(blocks[3]["runs"]) == "weiter." and blocks[3]["cont"] is True


def test_a_definition_beside_its_paragraph_does_not_end_the_text(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nEins [^1].\n\n[^1]: Erste Note.\n\n"
                                         "[p. 2]\n\nZwei [^2].\n\n[^2]: Zweite Note.\n"))
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"), ("para", None)]
    assert [_text(m["notes"][k]["runs"]) for k in ("1", "2")] == ["Erste Note.", "Zweite Note."]


def test_with_a_sidecar_a_marker_it_does_not_know_stays_text(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nMidrash Tanhuma B 1 [p. 73, ed. Buber] ist Buchtext.\n",
                               labels=["1"]))
    assert _kinds(m) == [("page", "1"), ("para", None)]
    assert "[p. 73, ed. Buber]" in _text(_body(m)[1]["runs"])


def test_a_quote_of_several_lines_is_verse_with_stanzas_and_a_source(tmp_path):
    body = ("[p. 1]\n\n>Erste Zeile,\n>zweite Zeile.\n>\n>Neue Strophe.\n>>Ps 1,1\n\n"
            ">Ein Prosazitat in einer Zeile.\n")
    blocks = _body(document_model(_master(tmp_path, body)))
    verse = [b for b in blocks if b["t"] == "quote" and b.get("verse")]
    assert [_text(b["runs"]) for b in verse] == ["Erste Zeile,", "zweite Zeile.", "Neue Strophe."]
    assert [b["gap"] for b in verse] == ["first", "", "stanza"]
    attribution = next(b for b in blocks if b["t"] == "attribution")
    assert _text(attribution["runs"]) == "Ps 1,1" and attribution["end"] is True
    prose = [b for b in blocks if b["t"] == "quote" and not b.get("verse")]
    assert [_text(b["runs"]) for b in prose] == ["Ein Prosazitat in einer Zeile."]


def test_a_pipe_table_is_a_table(tmp_path):
    m = document_model(_master(tmp_path, "| a | b | c |\n| --- | --- | --- |\n| 1 | 2 | 3 |\n"))
    table = _body(m)[0]
    assert table["t"] == "table" and table["cols"] == 3
    assert [[_text(c) for c in row] for row in table["rows"]] == [["a", "b", "c"], ["1", "2", "3"]]
    # The row above the rule is the head, and names the columns.
    assert table["head"] == 1 and table["columns"] == ["a", "b", "c"]


# the runs ------------------------------------------------------------------

def test_emphasis_escapes_and_an_underscore_inside_a_word(tmp_path):
    m = document_model(_master(tmp_path, "Die _Antiquitates_ und *Vita*, \\*Abbasid, snake_case.\n"))
    runs = _body(m)[0]["runs"]
    assert [r["s"] for r in runs if r.get("i")] == ["Antiquitates", "Vita"]
    assert _text(runs) == "Die Antiquitates und Vita, *Abbasid, snake_case."


def test_a_note_anchor_sits_close_to_its_word(tmp_path):
    m = document_model(_master(tmp_path, "Ein Wort [^1] und mehr.\n\n[^1]: Die Note.\n"))
    runs = _body(m)[0]["runs"]
    assert runs[0] == {"t": "text", "s": "Ein Wort"}
    assert runs[1] == {"t": "note", "id": 1}
    assert m["notes"]["1"] == {"printed": "1", "end": False, "back": False,
                               "runs": [{"t": "text", "s": "Die Note."}]}


def test_greek_and_hebrew_get_a_language_of_their_own(tmp_path):
    m = document_model(_master(tmp_path, "Der λόγος καὶ ἀλήθεια und בְּרִית שָׁלוֹם hier.\n"))
    langs = [(r.get("lang"), r["s"]) for r in _body(m)[0]["runs"]]
    assert ("el", "λόγος καὶ ἀλήθεια") in langs
    assert ("he", "בְּרִית שָׁלוֹם") in langs


def test_the_printed_number_comes_from_the_notes_sidecar_and_note_0_is_a_star(tmp_path):
    body = "Titel [^0] und Text [^1].\n\n[^0]: Dank.\n\n[^1]: Erste.\n"
    m = document_model(_master(tmp_path, body, notes={1: 195}))
    assert m["notes"]["1"]["printed"] == "195"
    assert m["notes"]["0"]["printed"] == "*"
    # the printed 0 decides, not the id: a contribution's note of thanks
    body = "Titel und Text [^7].\n\n[^7]: Dank.\n"
    m = document_model(_master(tmp_path, body, notes={7: 0}))
    assert m["notes"]["7"]["printed"] == "*"



def test_the_note_form_of_the_original_is_printed_unless_another_is_asked(tmp_path):
    body = "Ein Wort [^1] und [^2].\n\n[^1]: Erste.\n\n[^2]: Zweite.\n"
    extra = 'note_form: parenthesis (40 of 42 notes numbered "1)")\n'
    m = document_model(_master(tmp_path, body, extra=extra, notes={1: 1, 2: 0}))
    assert m["notes"]["1"]["printed"] == "1)"
    assert m["notes"]["2"]["printed"] == "*)"
    assert m["meta"]["note_form"] == {"original": "parenthesis", "set": "parenthesis"}
    m = document_model(_master(tmp_path, body, extra=extra), note_form="superscript")
    assert m["notes"]["1"]["printed"] == "1"
    # a master that names no form prints raised numbers
    m = document_model(_master(tmp_path, body))
    assert m["notes"]["1"]["printed"] == "1"


def test_a_translation_is_hyphenated_in_its_own_language_and_titled_by_its_heading(tmp_path):
    body = ("# Josephus’ Darstellung des Pinhas\n\n[p. 1]\n\nDer Text ist auf Deutsch, und die "
            "Sätze sind es auch, mit den Wörtern, die das Deutsche hat, und nicht die eines "
            "anderen Textes, der in einer anderen Sprache geschrieben wurde.\n")
    m = document_model(_master(tmp_path, body, extra='title: "Josephus’s Portrayal"\nlanguage: en\n'))
    assert m["meta"]["lang"] == "de"
    assert m["meta"]["title"] == "Josephus’ Darstellung des Pinhas"


def test_an_author_list_in_the_front_matter_is_read(tmp_path):
    m = document_model(_master(tmp_path, "Text.\n", extra='author:\n  - "[[David Bernat]]"\n'))
    assert m["meta"]["author"] == "David Bernat"


# the labels ----------------------------------------------------------------

def test_labels_count_the_pages_a_page_of_the_original_ran_over_to():
    marks = [{"label": "1", "page": 2}, {"label": "2", "page": 3}, {"label": "3", "page": 5}]
    labels, overflow = _labels(marks, 5, per_page=1)
    assert labels == ["", "1", "2a", "2b", "3"]
    assert overflow == ["2"]


def test_tablet_labels_always_carry_a_letter():
    marks = [{"label": "1", "page": 1}, {"label": "2", "page": 3}, {"label": "3", "page": 7}]
    labels, overflow = _labels(marks, 8, per_page=2)
    assert labels == ["1a", "1b", "2a", "2b", "2c", "2d", "3a", "3b"]
    assert overflow == ["2"]


# a real setting --------------------------------------------------------------

def test_a_master_is_set_with_the_original_page_numbers_as_pdf_labels(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    long = " ".join(["Ein Satz, der die Seite füllt und weiterläuft."] * 160)
    body = (f"[p. 1]\n\n# Kapitel\n\nKurz [^1].\n\n[p. 2]\n\n{long}\n\n[p. 3]\n\nEnde.\n\n"
            "[^1]: Eine Note.\n")
    out = tmp_path / "book.pdf"
    report = typeset(_master(tmp_path, body), out, "page_for_page", size=10.5, title_page=False)
    reader = pypdf.PdfReader(str(out))
    labels = [reader.page_labels[i] for i in range(len(reader.pages))]
    assert labels[0] == "1" and labels[-1] == "3"
    assert labels[1:-1] == ["2a", "2b"] or labels[1:-1][:2] == ["2a", "2b"]
    assert report.overflow == ["2"]
    assert "Eine Note" in reader.pages[0].extract_text()


def test_the_reference_size_goes_down_until_no_page_runs_over(tmp_path, monkeypatch):
    pytest.importorskip("pypdf")
    import scriptor.typeset as ts

    # Above 10 pt the first page runs over: within the share, but in the
    # reference profile it would put the rest out of recto and verso.
    def fake(model, prof, size):
        per, over = prof["per_page"], size > 10
        marks = [{"label": str(i), "page": 1 + (i - 1) * per + (per if over and i > 1 else 0)}
                 for i in range(1, 41)]
        return b"", marks, marks[-1]["page"] + per - 1

    monkeypatch.setattr(ts, "_compile", fake)
    monkeypatch.setattr(ts, "document_model", lambda *a, **k: {
        "meta": {"master": "m", "format_version": "", "flow": False}, "blocks": [],
        "missing_images": []})
    monkeypatch.setattr("pypdf.PdfReader", lambda *a: type("R", (), {"pages": [], "pdf_header": "%PDF-1.7"})())
    monkeypatch.setattr("pypdf.PdfWriter", lambda **k: _NullWriter())
    # Libertinus: the profile's sizes are its own, unscaled.
    report = ts.typeset(tmp_path / "m.md", tmp_path / "m.pdf", "page_for_page", font="libertinus")
    assert report.size == 10 and not report.overflow
    # The tablet keeps its pages in step by itself (four, never three): the
    # share is enough there.
    report = ts.typeset(tmp_path / "m.md", tmp_path / "m.pdf", "tablet", font="libertinus")
    assert report.size == 11.5 and report.overflow == ["1"]


class _NullWriter:
    def __init__(self):
        self.viewer_preferences = type("V", (), {})()

    def add_metadata(self, _): pass
    def set_page_label(self, *a, **k): pass
    def create_viewer_preferences(self): pass
    def write(self, _): pass


# endnotes ---------------------------------------------------------------------

def _endnotes(tmp_path, records):
    (tmp_path / "book.md.notes.json").write_text(json.dumps({"version": 1, "notes": [
        {"id": i, "number": n, "printed_on": {"label": on, "occurrence": 1, "position": 0},
         "collection": c} for i, n, on, c in records]}), encoding="utf-8")


def test_endnotes_fill_the_frame_of_their_notes_section(tmp_path):
    master = _master(tmp_path, "[p. 1]\n\nText [^1] und [^2].\n\n[p. 9]\n\n# Anmerkungen\n\n"
                               "## Zum ersten Kapitel\n\n[p. 10]\n\n# Register\n\n"
                               "[^1]: Erste.\n\n[^2]: Zweite.\n")
    _endnotes(tmp_path, [(1, 1, "9", "Zum ersten Kapitel"), (2, 2, "9", "Zum ersten Kapitel")])
    m = document_model(master)
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "9"), ("heading", 1),
                         ("heading", 2), ("endnote", None), ("endnote", None),
                         ("page", "10"), ("heading", 1)]
    assert m["notes"]["1"]["end"] is True and m["notes"]["1"]["printed"] == "1"


def test_an_endnote_leads_back_to_its_first_anchor(tmp_path):
    master = _master(tmp_path, "[p. 1]\n\nText [^1] und noch einmal [^1].\n\n[p. 9]\n\n# Anmerkungen\n\n"
                               "## Zum ersten Kapitel\n\n[^1]: Erste.\n")
    _endnotes(tmp_path, [(1, 1, "9", "Zum ersten Kapitel")])
    m = document_model(master)
    anchors = [r for r in _body(m)[1]["runs"] if r["t"] == "note"]
    assert [r.get("back", False) for r in anchors] == [True, False]
    assert m["notes"]["1"]["back"] is True


def test_a_flowing_setting_begins_its_count_at_the_first_arabic_page(tmp_path):
    master = _master(tmp_path, "[p. ix]\n\n# Danksagung\n\nDank.\n\n[p. 1]\n\n# Einleitung\n\nText.\n")
    blocks = document_model(master, flow=True)["blocks"]
    kinds = [b["t"] for b in blocks]
    body = kinds.index("body")
    assert _text(blocks[body + 1]["runs"]) == "Einleitung" and blocks[body]["front"] is True
    assert any(b["t"] == "heading" and _text(b["runs"]) == "Danksagung" for b in blocks[:body])


def test_without_a_frame_the_notes_section_is_set_before_the_pages_printed_after_it(tmp_path):
    master = _master(tmp_path, "[p. 1]\n\nText [^1] und [^2].\n\n[p. 3]\n\n# Bibliographie\n\n"
                               "[^1]: Erste.\n\n[^2]: Zweite.\n")
    _endnotes(tmp_path, [(1, 1, "2", "Einleitung"), (2, 1, "2", "1. Kapitel")])
    m = document_model(master)
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"), ("heading", 1),
                         ("heading", 2), ("endnote", None), ("heading", 2), ("endnote", None),
                         ("page", "3"), ("heading", 1)]
    assert [m["notes"][k]["printed"] for k in ("1", "2")] == ["1", "1"]


def test_a_flowing_setting_sets_endnotes_as_footnotes_and_marks_the_pages(tmp_path):
    master = _master(tmp_path, "[p. 1]\n\nEin Satz läuft [p. 2] weiter [^1].\n\n[p. 3]\n\n"
                               "Neuer Absatz.\n\n[p. 9]\n\n# Anmerkungen\n\n[^1]: Erste.\n")
    _endnotes(tmp_path, [(1, 1, "9", None)])
    m = document_model(master, flow=True)
    assert _kinds(m) == [("para", None), ("para", None)]
    first, second = _body(m)
    assert [r.get("label") for r in first["runs"] if r["t"] == "page"] == ["1", "2"]
    assert _text(first["runs"]) == "Ein Satz läuft weiter."
    assert second["runs"][0] == {"t": "page", "label": "3"}
    assert m["notes"]["1"]["end"] is False


# front matter -------------------------------------------------------------------

def test_the_front_matter_drops_the_title_and_sets_contents_of_its_own(tmp_path):
    master = _master(tmp_path, "# Das Buch\n\n*Von Jemand*\n\n## Vorbemerkung\n\nText.\n\n"
                               "## Inhaltsverzeichnis\n\n- I. Kapitel … 1\n\n## Abkürzungen\n\n"
                               "- A = B\n\n## I. Kapitel\n\n[p. 1] Anfang.\n",
                     version="0.6.0", extra='title: "Das Buch"\n')
    m = document_model(master)
    front = m["blocks"][:next(i for i, b in enumerate(m["blocks"]) if b["t"] == "body")]
    assert [b["t"] for b in front] == ["dedication", "break", "heading", "para", "toc",
                                       "break", "heading", "item"]
    assert _kinds(m)[:2] == [("page", "1"), ("heading", 1)]  # chapters on ## are chapters


def test_the_front_matter_region_goes_to_the_verso_and_names_the_title(tmp_path):
    master = _master(tmp_path, "[region: front-matter]\n\nDas Buch\nVerlag\n\nCopyright 2007\n\n"
                               "[region: main]\n\n[p. 1]\n\nText.\n")
    m = document_model(master)
    assert m["meta"]["title"] == "Das Buch"
    assert len(m["imprint"]) == 2 and _text(m["imprint"][1]) == "Copyright 2007"
    assert _kinds(m) == [("page", "1"), ("para", None)]


BOOK_FRONT = (
    "[region: front-matter]\n\n[p. i]\n\n### Das Buch\n\n" + "Klappentext. " * 40 + "\n\n"
    "[p. ii]\n\n[p. iii]\n\n# DAS BUCH\n### Untertitel\n## AUTOR\n\nVerlag, Ort\n\n"
    "[p. iv]\n\nCopyright 2007\nAlle Rechte vorbehalten.\n\n[p. v]\n\nFür N. N.\n\n[p. vi]\n\n"
    "[region: main]\n\n[p. 1]\n\nText.\n"
)


def test_a_book_s_front_matter_is_set_page_by_page_on_its_sides(tmp_path):
    """Partner, Murdered Magicians: flaps, title page, imprint and dedication
    went onto one verso as small text, the hand-set markers printed."""
    m = document_model(_master(tmp_path, BOOK_FRONT, labels=["1"]))
    pages = m["front_pages"]
    # The blank pages ii and vi go; each page keeps its side.
    assert [(p["label"], p["side"], p["kind"]) for p in pages] == [
        ("i", "recto", "page"), ("iii", "recto", "title"),
        ("iv", "verso", "imprint"), ("v", "recto", "short")]
    # A title page set line under line: its headings are headings.
    assert [(b["t"], b.get("depth")) for b in pages[1]["blocks"]] == [
        ("heading", 1), ("heading", 3), ("heading", 2), ("para", None)]
    assert m["imprint"] == []
    # Nothing of it in the text, nor among its headings.
    assert _kinds(m) == [("page", "1"), ("para", None)]


def test_a_heading_over_a_blurb_does_not_make_a_title_page(tmp_path):
    m = document_model(_master(tmp_path, BOOK_FRONT, labels=["1"]))
    assert m["front_pages"][0]["kind"] == "page"


def test_the_pdf_sets_the_front_pages_recto_and_verso(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    out = tmp_path / "book.pdf"
    typeset(_master(tmp_path, BOOK_FRONT, labels=["1"]), out, "page_for_page", size=10.5, flow=True)
    pages = [p.extract_text() for p in pypdf.PdfReader(str(out)).pages]
    # flaps (recto), blank, title (recto), imprint with this setting's note
    # (verso), dedication (recto), blank, text (recto)
    assert "Klappentext" in pages[0] and not pages[1].strip()
    assert "DAS BUCH" in pages[2] and "#" not in pages[2]
    assert "Copyright 2007" in pages[3] and "Scriptor" in pages[3]
    assert "Für N. N." in pages[4] and not pages[5].strip()
    assert "Text." in pages[6]
    assert not any("[p." in p for p in pages)


def test_a_title_image_comes_first_and_the_front_pages_keep_their_images(tmp_path):
    """Goodman, Ruling Class: the title image stood behind the source's front
    matter, and its maps were left out."""
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    Image = pytest.importorskip("PIL.Image")
    from scriptor.typeset import typeset

    for name in ("titel.png", "karte.png"):
        Image.new("RGB", (60, 90), "black").save(tmp_path / name)
    body = ("![[titel.png]]\n\n" + BOOK_FRONT.replace(
        "[p. v]\n\nFür N. N.\n\n", "[p. v]\n\nFür N. N.\n\n[p. vi]\n\n![[karte.png]]\n\nKarte 1.\n\n")
        .replace("[p. vi]\n\n[region: main]", "[region: main]"))
    out = tmp_path / "book.pdf"
    typeset(_master(tmp_path, body, labels=["1"]), out, "page_for_page", size=10.5, flow=True)
    reader = pypdf.PdfReader(str(out))
    images = [len(p.images) for p in reader.pages]
    texts = [p.extract_text() for p in reader.pages]
    assert images[0] == 1 and not texts[0].strip()
    assert "Klappentext" in texts[2]
    karte = next(i for i, t in enumerate(texts) if "Karte 1." in t)
    assert images[karte] == 1 and sum(images) == 2


def test_epub_and_word_keep_the_front_pages(tmp_path):
    from scriptor.typeset.docx import write_docx
    from scriptor.typeset.epub import write_epub
    import zipfile

    master = _master(tmp_path, BOOK_FRONT, labels=["1"])
    write_epub(master, tmp_path / "book.epub")
    write_docx(master, tmp_path / "book.docx")
    epub = zipfile.ZipFile(tmp_path / "book.epub")
    html = "".join(epub.read(n).decode() for n in sorted(epub.namelist()) if n.endswith(".xhtml"))
    assert html.index("Klappentext") < html.index("DAS BUCH") < html.index("Copyright 2007")
    doc = zipfile.ZipFile(tmp_path / "book.docx").read("word/document.xml").decode()
    assert doc.index("Klappentext") < doc.index("DAS BUCH") < doc.index("Copyright 2007")


def test_a_front_matter_region_without_pages_stays_the_imprint(tmp_path):
    master = _master(tmp_path, "[region: front-matter]\n\nDas Buch\nVerlag\n\n"
                               "[region: main]\n\n[p. 1]\n\nText.\n", labels=["1"])
    m = document_model(master)
    assert m["front_pages"] == [] and len(m["imprint"]) == 1


def test_the_paragraphs_of_a_bibliography_or_an_index_are_entries(tmp_path):
    master = _master(tmp_path, "[p. 1]\n\nText.\n\n[region: bibliography]\n\n# Literatur\n\n"
                               "Abel, A., Ein Buch, 1900.\n\n[region: index]\n\nAbel 1\n\n"
                               "[region: main]\n\nWieder Text.\n")
    paras = [b for b in document_model(master)["blocks"] if b["t"] == "para"]
    assert [bool(b.get("entry")) for b in paras] == [False, True, True, False]


def test_front_matter_counts_up_to_a_roman_first_page():
    from scriptor.typeset import _front_start
    assert _front_start(3, "vii") == 4
    assert _front_start(3, "1") == 1
    assert _front_start(9, "vii") == 1
    assert _front_start(1, "II") == 1


# images ---------------------------------------------------------------------------

def _png(width=2, height=3):
    """A small grey PNG, written by hand."""
    import struct
    import zlib

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    rows = b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


PNG = _png()


def test_an_image_is_found_in_an_attachments_folder_above_the_master(tmp_path):
    from scriptor.typeset.model import find_image
    (tmp_path / "attachments").mkdir()
    (tmp_path / "attachments" / "Pasted image 1.png").write_bytes(PNG)
    (tmp_path / "BÜCHER" / "Band").mkdir(parents=True)
    master = tmp_path / "BÜCHER" / "Band" / "book.md"
    assert find_image("Pasted image 1.png", master) == tmp_path / "attachments" / "Pasted image 1.png"
    assert find_image("fehlt.png", master) is None


def test_a_title_image_is_the_first_page_and_the_front_matter_its_description(tmp_path):
    (tmp_path / "titel.png").write_bytes(PNG)
    master = _master(tmp_path, "# Das Buch\n\n*Von Jemand*\n\n![[titel.png]]\n\n[p. II]\n\n"
                               "Gedruckt in Wien.\n\n[p. 1]\n\nText.\n",
                     extra='title: "Das Buch"\n')
    m = document_model(master)
    title, body = m["blocks"][0], m["blocks"][1]
    assert title["t"] == "titleimage" and title["path"].endswith("titel.png")
    assert title["alt"] == "Das Buch\nVon Jemand"
    assert body == {"t": "body", "front": False}
    assert _kinds(m) == [("page", "II"), ("para", None), ("page", "1"), ("para", None)]
    assert _body(m)[0]["first"] is True


def test_the_image_first_and_the_title_page_transcribed_after_it(tmp_path):
    # The usual order: the image opens the document, the transcription follows.
    (tmp_path / "titel.png").write_bytes(PNG)
    master = _master(tmp_path, "![[titel.png]]\n\n# Das Buch\n\n*Von Jemand*\n\nWien 1929\n\n"
                               "[p. II]\n\nGedruckt in Wien.\n", extra='title: "Das Buch"\n')
    m = document_model(master)
    title, body = m["blocks"][0], m["blocks"][1]
    assert title["t"] == "titleimage" and title["own_verso"] is False
    assert title["alt"] == "Das Buch\nVon Jemand\nWien 1929"
    assert body == {"t": "body", "front": False}
    assert _kinds(m) == [("page", "II"), ("para", None)]


def test_front_matter_after_a_title_image_is_set_after_it(tmp_path):
    (tmp_path / "titel.png").write_bytes(PNG)
    master = _master(tmp_path, "![[titel.png]]\n\n# Das Buch\n\nVerlag\n\n## Inhalt\n\n- I. Kapitel … 1\n\n"
                               "[p. 1]\n\nText.\n", extra='title: "Das Buch"\n')
    m = document_model(master)
    assert m["blocks"][0]["alt"] == "Das Buch\nVerlag"
    assert [b["t"] for b in m["blocks"][:3]] == ["titleimage", "toc", "body"]
    assert m["blocks"][0]["own_verso"] is True and m["blocks"][2]["front"] is True


def test_a_title_image_before_a_recto_page_gets_a_verso_of_its_own(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    (tmp_path / "titel.png").write_bytes(PNG)
    master = _master(tmp_path, "# Aufsatz\n\n![[titel.png]]\n\n[p. 197]\n\nText.\n\n[p. 198]\n\nWeiter.\n")
    assert document_model(master)["blocks"][0]["own_verso"] is True
    out = tmp_path / "a.pdf"
    typeset(master, out, "page_for_page", size=10.5)
    reader = pypdf.PdfReader(str(out))
    assert [reader.page_labels[i] for i in range(len(reader.pages))] == ["i", "ii", "197", "198"]


def test_an_image_not_found_is_named_and_left_out(tmp_path):
    master = _master(tmp_path, "[p. 1]\n\n![Register](register.png)\n\n[p. 2]\n\nText.\n")
    m = document_model(master)
    assert m["missing_images"] == ["register.png"]
    image = next(b for b in m["blocks"] if b["t"] == "image")
    assert image["path"] is None and image["alone"] is True and image["alt"] == "Register"


def test_a_hard_line_break_keeps_the_verse_lines(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\n> Erste Zeile,  \n> zweite Zeile\\\n> dritte.\n"))
    verse = [b for b in _body(m) if b["t"] == "quote"]
    assert all(b["verse"] for b in verse)
    assert [_text(b["runs"]) for b in verse] == ["Erste Zeile,", "zweite Zeile", "dritte."]


def test_a_title_image_is_set_as_page_i_and_the_text_begins_on_its_verso(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    (tmp_path / "titel.png").write_bytes(PNG)
    body = "# Das Buch\n\n![[titel.png]]\n\n[p. II]\n\nGedruckt in Wien.\n\n[p. III]\n\nGewidmet.\n\n[p. 1]\n\nText.\n"
    out = tmp_path / "book.pdf"
    typeset(_master(tmp_path, body, extra='title: "Das Buch"\n'), out, "page_for_page", size=10.5)
    reader = pypdf.PdfReader(str(out))
    assert [reader.page_labels[i] for i in range(len(reader.pages))] == ["I", "II", "III", "1"]
    assert "Gedruckt in Wien" in reader.pages[1].extract_text()
    assert "Neusatz" in reader.pages[1].extract_text()
    assert reader.pages[0].extract_text().strip() == ""


def test_a_flowing_setting_counts_its_own_pages(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    long = " ".join(["Ein Satz, der die Seite füllt und weiterläuft."] * 160)
    body = f"[p. 1]\n\n# Kapitel\n\nKurz [^1].\n\n[p. 2]\n\n{long}\n\n[p. 3]\n\nEnde.\n\n[^1]: Eine Note.\n"
    out = tmp_path / "book.pdf"
    report = typeset(_master(tmp_path, body), out, "page_for_page", size=10.5, flow=True)
    reader = pypdf.PdfReader(str(out))
    labels = [reader.page_labels[i] for i in range(len(reader.pages))]
    assert labels[:3] == ["i", "ii", "1"] and labels[-1] == str(len(labels) - 2)
    assert report.flow and not report.overflow
    assert "[2]" in reader.pages[2].extract_text()


def test_margin_marks_set_the_page_number_beside_the_line(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    body = "[p. 1]\n\nEin Satz läuft [p. 2] weiter.\n"
    out = tmp_path / "book.pdf"
    typeset(_master(tmp_path, body), out, "page_for_page", size=10.5, flow=True, marks="margin")
    text = pypdf.PdfReader(str(out)).pages[2].extract_text()
    assert "|" in text and "[2]" not in text and "2" in text.replace("1", "")


# acceptance ------------------------------------------------------------------------

def _checker_says(monkeypatch, results, returncode=0):
    import subprocess

    from scriptor.typeset import acceptance

    report = {"ok": True, "steps": [{"result": [{}]}, {"result": [{"results": results}]}]}
    monkeypatch.setattr(acceptance, "checker", lambda: "pdfcraft-cli")
    monkeypatch.setattr(acceptance.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, returncode, json.dumps(report).encode("utf-8"), b""))
    return acceptance


def test_the_acceptance_fails_on_a_rule_the_setting_breaks(monkeypatch, tmp_path):
    acceptance = _checker_says(monkeypatch, [
        {"rule": "tagged-pdf", "status": "passed", "findings": []},
        {"rule": "logical-reading-order", "status": "manual", "findings": []},
        {"rule": "title", "status": "failed", "findings": [{"message": "no title", "page": None}]},
    ])
    result = acceptance.accept(tmp_path / "book.pdf")
    assert not result.ok and result.failed == [("title", ["no title"])]
    assert (result.passed, result.manual) == (1, 1)


def test_a_rule_failed_by_typsts_own_tagging_is_known_not_failed(monkeypatch, tmp_path):
    acceptance = _checker_says(monkeypatch, [
        {"rule": "lbl-lbody", "status": "failed",
         "findings": [{"message": "Lbl element on page 3: not in an LI", "page": 3}]},
    ])
    result = acceptance.accept(tmp_path / "book.pdf")
    assert result.ok and result.known == [("lbl-lbody", 1)]


def test_without_the_checker_nothing_is_passed(monkeypatch, tmp_path):
    from scriptor.typeset import acceptance

    monkeypatch.setattr(acceptance, "checker", lambda: None)
    result = acceptance.accept(tmp_path / "book.pdf")
    assert not result.checked and not result.ok and "PDFCRAFT_CLI" in result.text()


# parallel text -------------------------------------------------------------------------

def test_the_parallel_text_with_its_original_is_one_file_of_spreads(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    original = tmp_path / "original.pdf"
    w = pypdf.PdfWriter()
    for _ in range(4):  # a cover, then the pages 1-3
        w.add_blank_page(width=500, height=700)
    w.write(str(original))
    master = _master(tmp_path, "[p. 1]\n\nEins.\n\n[p. 2]\n\nZwei.\n\n[p. 3]\n\nDrei.\n",
                     labels=["1", "2", "3"])
    # The sidecar says the source's page 1 is the second page of its PDF.
    pages = [{"pos": i + 2, "label": l, "source": "printed", "confidence": 1.0}
             for i, l in enumerate(["1", "2", "3"])]
    (tmp_path / "book.md.pagination.json").write_text(json.dumps(
        {"version": 1, "profile": {}, "segments": [], "pages": pages, "rejected": []}), encoding="utf-8")
    out = tmp_path / "book.pdf"
    typeset(master, out, "parallel", title_page=False, original=original)
    reader = pypdf.PdfReader(str(out))
    assert [reader.page_labels[i] for i in range(len(reader.pages))] == ["1", "1", "2", "2", "3", "3"]
    widths = [float(p.mediabox.width) for p in reader.pages]
    assert widths[0::2] == [500, 500, 500] and all(x != 500 for x in widths[1::2])
    assert reader.page_layout == "/TwoPageLeft"
    with pytest.raises(ValueError):
        typeset(master, tmp_path / "x.pdf", "page_for_page", original=original)


def test_the_parallel_text_sets_each_page_of_the_original_on_one_page_run_on_where_needed(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    long = " ".join(["Ein Satz, der die Seite füllt und weiterläuft."] * 160)
    body = f"[p. 1]\n\nKurz.\n\n[p. 2]\n\n{long}\n\n[p. 3]\n\nEnde.\n"
    master = _master(tmp_path, body, labels=["1", "2", "3"])
    out = tmp_path / "book.pdf"
    report = typeset(master, out, "parallel", title_page=False)
    reader = pypdf.PdfReader(str(out))
    labels = [reader.page_labels[i] for i in range(len(reader.pages))]
    heights = [float(p.mediabox.height) for p in reader.pages]
    # One page each; a short page keeps the original's height (without the
    # original's PDF: half as high again as wide), the long one runs on and
    # is counted as having run over.
    assert labels == ["1", "2", "3"] and report.overflow == ["2"]
    assert abs(heights[0] - heights[2]) < 0.5 and heights[1] > 1.5 * heights[0]
    widths = {round(float(p.mediabox.width)) for p in reader.pages}
    assert len(widths) == 1 and abs(heights[0] / float(reader.pages[0].mediabox.width) - 1.5) < 0.01
    # Which page of the source PDF each label stands for, from the sidecar.
    assert json.loads(reader.metadata["/ScriptorOriginalPages"]) == [["1", 1], ["2", 2], ["3", 3]]


def test_the_parallel_text_with_extra_pages_has_the_size_of_the_originals(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    original = tmp_path / "original.pdf"
    w = pypdf.PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=400, height=640)
    w.write(str(original))
    long = " ".join(["Ein Satz, der die Seite füllt und weiterläuft."] * 160)
    body = f"[p. 1]\n\nKurz.\n\n[p. 2]\n\n{long}\n\n[p. 3]\n\nEnde.\n"
    master = _master(tmp_path, body, labels=["1", "2", "3"])

    alone = tmp_path / "alone.pdf"
    report = typeset(master, alone, "parallel", title_page=False, overrun="extra")
    reader = pypdf.PdfReader(str(alone))
    labels = [reader.page_labels[i] for i in range(len(reader.pages))]
    assert labels[0] == "1" and labels[-1] == "3" and report.overflow == ["2"]
    assert labels[1:-1] == ["2" + c for c in "abcdefgh"[:len(labels) - 2]]
    # Without the original, a page half as high again as wide.
    page = reader.pages[0].mediabox
    assert float(page.height) / float(page.width) == pytest.approx(1.5, abs=0.01)
    assert "extra page" in report.text()

    out = tmp_path / "book.pdf"
    typeset(master, out, "parallel", title_page=False, overrun="extra", original=original)
    reader = pypdf.PdfReader(str(out))
    spread = [reader.page_labels[i] for i in range(len(reader.pages))]
    assert spread[:2] == ["1", "1"] and spread[-2:] == ["3", "3"]
    # Beside every extra page the original's page 2 stands again.
    middle = spread[2:-2]
    assert len(middle) >= 4 and set(middle[0::2]) == {"2"}
    assert middle[1::2] == ["2" + c for c in "abcdefgh"[:len(middle) // 2]]
    # Beside the original, the original's size.
    sizes = {(round(float(p.mediabox.width)), round(float(p.mediabox.height)))
             for p in reader.pages[1::2]}
    assert sizes == {(400, 640)}
    with pytest.raises(ValueError):
        typeset(master, tmp_path / "x.pdf", "page_for_page", overrun="extra")


def test_a_running_head_carries_the_main_title_cut_at_a_word():
    from scriptor.typeset.model import running_head

    assert running_head("Gesta Karoli") == "Gesta Karoli"
    assert running_head("Die Nobilität der Kaiserzeit (mit Übersetzungen)") ==         "Die Nobilität der Kaiserzeit"
    assert running_head("Das Reich (1150–1250)") == "Das Reich (1150–1250)"
    long = ("Die Nobilität der Kaiserzeit: Eine Untersuchung über die Zusammensetzung "
            "der herrschenden Klasse")
    assert running_head(long) == "Die Nobilität der Kaiserzeit"
    words = " ".join(["Wort"] * 20)
    cut = running_head(words)
    assert cut.endswith(" …") and len(cut) <= 62 and "Wor …" not in cut


def test_the_profiles_old_names_are_still_understood(tmp_path):
    from scriptor.typeset import ALIASES, PROFILES
    assert ALIASES == {"reference": "page_for_page", "synopse": "parallel"}
    assert all(new in PROFILES for new in ALIASES.values())


def test_a_page_mark_right_before_the_main_region_opens_its_first_page(tmp_path):
    # "[p. 173]" set by hand above "[region: main]" says what it says below it:
    # the page is the text's first, not a page of the front matter.
    body = ("[region: front-matter]\n\nCover sheet of the journal.\n\n[p. 173]\n\n"
            "[region: main]\n\n# Title\n\nText.\n\n[p. 174]\n\nMore.\n")
    m = document_model(_master(tmp_path, body))
    assert ("page", "173") in _kinds(m) and not any(p.get("label") == "173" for p in m.get("front", []))


def test_the_parallel_text_leaves_no_page_blank_for_recto_or_verso(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    body = ("[region: front-matter]\n\nCover sheet of the journal.\n\n[region: main]\n\n"
            "[p. 1]\n\n# Title\n\nText.\n\n[p. 2]\n\nMore.\n")
    master = _master(tmp_path, body, labels=["1", "2"])
    out = tmp_path / "book.pdf"
    typeset(master, out, "parallel")
    reader = pypdf.PdfReader(str(out))
    assert all(p.extract_text().strip() for p in reader.pages)


def test_design_font_and_paper(tmp_path, monkeypatch):
    """An essay is set plain in Noto Serif, a book ornamented in EB Garamond;
    either can be chosen, and a flowing setting takes the paper asked for."""
    pytest.importorskip("pypdf")
    import scriptor.typeset as ts

    seen = {}

    def fake(model, prof, size):
        seen.update(prof=prof, meta=model["meta"], size=size)
        return b"", [{"label": "1", "page": 1}], 1

    def model_of(essay):
        return lambda *a, **k: {"meta": {"master": "m", "format_version": "", "flow": k.get("flow", False),
                                         "essay": essay}, "blocks": [], "missing_images": []}

    monkeypatch.setattr(ts, "_compile", fake)
    monkeypatch.setattr("pypdf.PdfReader", lambda *a: type("R", (), {"pages": [], "pdf_header": "%PDF-1.7"})())
    monkeypatch.setattr("pypdf.PdfWriter", lambda **k: _NullWriter())

    monkeypatch.setattr(ts, "document_model", model_of(True))
    r = ts.typeset(tmp_path / "m.md", tmp_path / "m.pdf", flow=True)
    assert (r.design, r.font) == ("plain", "Noto Serif") and seen["prof"]["fonts"][0] == "Noto Serif"
    assert seen["meta"]["font"] == "Noto Serif" and r.paper == "octavo"

    monkeypatch.setattr(ts, "document_model", model_of(False))
    r = ts.typeset(tmp_path / "m.md", tmp_path / "m.pdf", flow=True, paper="a4", font="gentium")
    assert (r.design, r.font) == ("ornamented", "Gentium Book Plus")
    assert seen["prof"]["width"] == 210 and seen["prof"]["outside"] > 60 and seen["prof"]["design"] == "ornamented"

    with pytest.raises(ValueError):
        ts.typeset(tmp_path / "m.md", tmp_path / "m.pdf", paper="a5")      # not flowing: the original's pages
    with pytest.raises(ValueError):
        ts.typeset(tmp_path / "m.md", tmp_path / "m.pdf", design="baroque")


def test_the_colophon_names_the_face():
    from scriptor.typeset import colophon
    model = {"meta": {"lang": "de", "master": "m.md", "flow": True, "font": "EB Garamond"}, "blocks": []}
    assert colophon.pdf(model, "page_for_page").endswith("Gesetzt aus der EB Garamond.")
    model["meta"]["lang"] = "en"
    assert colophon.pdf(model, "page_for_page").endswith("Set in EB Garamond.")


# the parallel text level with its original -------------------------------------------

def test_paragraphs_are_matched_to_the_beginnings_in_order():
    from scriptor.typeset import _match

    assert _match([0.1, 0.4, 0.7], [0.12, 0.45, 0.72]) == [0.12, 0.45, 0.72]
    # A beginning without its paragraph is passed over; the order holds.
    assert _match([0.1, 0.7], [0.1, 0.4, 0.68]) == [0.1, 0.68]
    # A paragraph far from every beginning goes without one.
    assert _match([0.1, 0.5, 0.9], [0.1, 0.9]) == [0.1, None, 0.9]
    # Verse goes to verse: a translation's verse without its original's
    # (a second translation of the same lines) goes without a height.
    assert _match([0.1, 0.3, 0.35], [0.1, 0.3], kinds=(["para", "display", "display"],
                                                        ["para", "display"])) == [0.1, 0.3, None]
    assert _match([0.1, 0.3], [0.1, 0.32], kinds=(["para", "para"], ["para", "display"])) == [0.1, None]


def test_an_author_line_under_the_title_goes_with_the_title(tmp_path):
    from scriptor.typeset.model import document_model

    master = _master(tmp_path, "# Der Titel\n\nAnna Muster\n\n[p. 1]\n\nText.\n", labels=["1"],
                     extra='title: "Der Titel"\nauthor: "Anna Muster"\n')
    texts = ["".join(r.get("s", "") for r in b.get("runs", [])) for b in document_model(master)["blocks"]]
    assert "Anna Muster" not in texts and "Text." in texts


def _scan(path, pages):
    """A PDF of printed pages: per page its paragraphs, each a list of lines,
    the first indented; a running head above."""
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for paras in pages:
        page = doc.new_page(width=420, height=640)
        page.insert_text((60, 50), "12          A RUNNING HEAD", fontsize=8)
        y = 90
        for lines in paras:
            for k, line in enumerate(lines):
                page.insert_text((60 + (14 if k == 0 else 0), y), line, fontsize=10)
                y += 13
            y += 2
    doc.save(str(path))


_LINE = "Lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod"


def test_the_type_area_and_the_beginnings_of_paragraphs_are_read_from_the_page(tmp_path):
    from scriptor.typeset import frame

    _scan(tmp_path / "o.pdf", [[[_LINE] * 6, [_LINE] * 9, [_LINE] * 4]])
    f = frame.read(tmp_path / "o.pdf", 1)
    assert f is not None
    # The running head is not text; the type area begins with the first line.
    assert f.top == pytest.approx(80 / 640, abs=0.02)
    assert f.left == pytest.approx(60 / 420, abs=0.02)
    starts = [round(s * 640) for s in f.starts]
    assert len(starts) == 3
    for got, want in zip(starts, (80, 80 + 6 * 13 + 2, 80 + 15 * 13 + 4)):
        assert abs(got - want) < 8


def test_the_parallel_text_begins_its_paragraphs_level_with_the_original(tmp_path):
    pytest.importorskip("typst")
    pymupdf = pytest.importorskip("pymupdf")
    from scriptor.typeset import typeset

    original = tmp_path / "original.pdf"
    _scan(original, [[[_LINE] * 4, [_LINE] * 18, [_LINE] * 3]])
    body = "[p. 1]\n\nKurz der erste.\n\nDer zweite Absatz, ebenfalls kurz.\n\nDer dritte.\n"
    master = _master(tmp_path, body, labels=["1"])
    out = tmp_path / "book.pdf"
    typeset(master, out, "parallel", title_page=False, overrun="extra", original=original)
    page = pymupdf.open(str(out))[1]
    tops = {}
    for x0, y0, x1, y1, text, *_ in page.get_text("blocks"):
        for word in ("erste", "zweite", "dritte"):
            if word in text:
                tops[word] = y0 / page.rect.height
    f = __import__("scriptor.typeset.frame", fromlist=["read"]).read(original, 1)
    for word, start in zip(("erste", "zweite", "dritte"), f.starts):
        assert abs(tops[word] - start) < 0.025, (word, tops[word], start)
    # And within the original's type area, not the full width of the page.
    left = min(b[0] for b in page.get_text("blocks") if "Absatz" in b[4]) / page.rect.width
    assert left == pytest.approx(f.left, abs=0.03)


def test_the_part_of_a_paragraph_that_ends_a_page_is_marked_and_can_carry_its_last_line_over():
    from scriptor.typeset import _carry_over, _page_ends

    text = lambda s: [{"t": "text", "s": s}]
    model = {"blocks": [{"t": "para", "runs": text("Ein langer Satz, der hier endet, in der")},
                        {"t": "page", "label": "2"},
                        {"t": "para", "cont": True, "runs": text("Geschichte weitergeht.")}]}
    _page_ends(model)
    assert model["blocks"][0]["ends"] == 0
    # Its last line holds "in der", a tenth of a line of a two-line part.
    moved = _carry_over(model, {0: (0.17, 2)})
    assert moved["blocks"][0]["runs"][-1]["s"] == "Ein langer Satz, der hier endet,"
    assert "".join(r["s"] for r in moved["blocks"][2]["runs"]) == "in der Geschichte weitergeht."


def test_a_lone_word_at_the_foot_of_a_page_does_not_stay_alone(tmp_path):
    pytest.importorskip("typst")
    pymupdf = pytest.importorskip("pymupdf")
    from scriptor.typeset import typeset

    words = "Wort " * 300
    master = _master(tmp_path, f"[p. 1]\n\n{words}das [p. 2] geht weiter.\n", labels=["1", "2"])
    out = tmp_path / "book.pdf"
    typeset(master, out, "page_for_page", title_page=False, size=10)
    page = pymupdf.open(str(out))[0]
    lines = [l for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
             if "".join(s["text"] for s in l["spans"]).strip() and l["spans"][0]["size"] > 9]
    last = max(lines, key=lambda l: l["bbox"][1])
    assert "".join(s["text"] for s in last["spans"]).strip() != "das"


def test_no_lone_word_at_a_parallel_page_s_foot_where_another_page_runs_on(tmp_path):
    """The parallel text whose page runs on downwards where it needs, one of
    its pages longer than the original's: the setting that takes the lone
    word up is held to that measure of overrun, and is kept."""
    pytest.importorskip("typst")
    pymupdf = pytest.importorskip("pymupdf")
    from scriptor.typeset import typeset

    # So many words that "das" stands alone on the last line of page 1.
    master = _master(tmp_path, f"[p. 1]\n\n{'Wort ' * 396}das [p. 2] geht weiter.\n\n"
                               f"[p. 3]\n\n{'Text ' * 2500}\n", labels=["1", "2", "3"])
    out = tmp_path / "book.pdf"
    typeset(master, out, "parallel", title_page=False, size=10, overrun="extended")
    doc = pymupdf.open(str(out))
    assert doc[2].rect.height > doc[0].rect.height + 100          # page 3 ran on
    lines = [l for b in doc[0].get_text("dict")["blocks"] for l in b.get("lines", [])
             if "".join(s["text"] for s in l["spans"]).strip() and l["spans"][0]["size"] > 9]
    last = max(lines, key=lambda l: l["bbox"][1])
    assert "".join(s["text"] for s in last["spans"]).strip() != "das"


def test_the_title_page_of_a_parallel_text_running_on_keeps_the_original_s_height(tmp_path):
    """Where the pages run on downwards as long as they need, the title page
    and its verso, matching no page of the original, are not cut to what
    they hold: they keep the original's height."""
    pytest.importorskip("typst")
    pymupdf = pytest.importorskip("pymupdf")
    from scriptor.typeset import typeset

    master = _master(tmp_path, "[p. 1]\n\nEin kurzer Text.\n\n[p. 2]\n\nNoch einer.\n",
                     labels=["1", "2"])
    out = tmp_path / "book.pdf"
    typeset(master, out, "parallel", size=10, overrun="extended")
    doc = pymupdf.open(str(out))
    heights = {round(page.rect.height) for page in doc}
    assert len(heights) == 1


def test_punctuation_and_a_dash_behind_a_page_marker_go_before_it(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nEin Satz über seine An"
                               "hänger [p. 2]. Einige mehr, dann [p. 3] – ein Einschub.\n"))
    paras = [b for b in _body(m) if b["t"] == "para"]
    assert [_text(b["runs"]) for b in paras] == [
        "Ein Satz über seine Anhänger.", "Einige mehr, dann –", "ein Einschub."]


def test_the_rest_of_a_long_note_goes_on_at_the_foot_of_the_next_page(tmp_path):
    from scriptor.typeset import _last_notes, _note_words, _split_notes

    words = " ".join(f"w{i}" for i in range(40))
    m = document_model(_master(tmp_path, "[p. 1]\n\nText mit Note [^1] hier.\n\n[p. 2]\n\n"
                               f"Weiter.\n\n[^1]: {words}\n"))
    found = _last_notes(m)
    assert found["1"][0] == 1 and found["1"][1] is not None
    cut = _split_notes(m, {"1": 10})
    assert _note_words(cut["notes"]["1"]["runs"]) == 30
    cont = cut["blocks"][found["1"][1]]["runs"][0]
    assert cont["t"] == "notecont" and _text(cont["runs"]) == " ".join(f"w{i}" for i in range(30, 40))


def test_a_section_break_is_a_block_and_its_form_comes_from_the_metadata(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nEins.\n\n* * *\n\nZwei.\n",
                               extra="section_break: blank\n"))
    assert _kinds(m) == [("page", "1"), ("para", None), ("section", None), ("para", None)]
    assert m["meta"]["section_break"] == "blank" and m["meta"]["section_mark"]
    plain = document_model(_master(tmp_path, "[p. 1]\n\nEins.\n\n***\n\nZwei.\n"))
    assert plain["meta"]["section_break"] == "asterisks"


def test_a_section_break_is_set(tmp_path):
    pytest.importorskip("typst")
    pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    master = _master(tmp_path, "[p. 1]\n\nEins.\n\n* * *\n\nZwei.\n", extra="section_break: tildes\n")
    report = typeset(master, tmp_path / "out.pdf", size=10.5)
    import pypdf
    text = "".join(p.extract_text() for p in pypdf.PdfReader(str(report.pdf)).pages)
    assert "~" in text and "Zwei" in text


def test_the_parallel_text_takes_the_size_the_original_s_type_looks(tmp_path):
    from scriptor.typeset import _size_of
    from scriptor.typeset.frame import Frame

    # A line pitch of 12.24 pt on a book's page, 15.83 pt on a scan's A4 page.
    book = {"1": {"frame": Frame(0.1, 0.9, 0.1, pitch=12.24 / 581)}}
    scan = {"1": {"frame": Frame(0.1, 0.9, 0.1, pitch=15.83 / 842)}}
    assert _size_of(book, 581 * 25.4 / 72, 10.0) == 10.5
    assert _size_of(scan, 842 * 25.4 / 72, 10.0) == 13.5
    assert _size_of({}, 200, 10.5) == 10.5
