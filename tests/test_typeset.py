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


def _kinds(model):
    return [(b["t"], b.get("label") or b.get("depth")) for b in model["blocks"]]


def _text(runs):
    return "".join(r.get("s", "") for r in runs)


# the blocks ---------------------------------------------------------------

def test_a_marker_on_a_line_of_its_own_is_a_page_and_the_heading_follows(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nText.\n\n[p. 2]\n\n# Kapitel\n\nWeiter.\n"))
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"),
                         ("heading", 1), ("para", None)]
    assert m["blocks"][0]["first"] is True


def test_before_0_7_a_heading_in_front_of_the_marker_moves_behind_it(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1] Text.\n\n# Kapitel\n\n[p. 2] Weiter.\n",
                               version="0.6.0"))
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"),
                         ("heading", 1), ("para", None)]


def test_a_page_break_inside_a_paragraph_cuts_it_into_a_continuing_part(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nEin Satz läuft [p. 2] weiter.\n"))
    blocks = m["blocks"]
    assert _kinds(m) == [("page", "1"), ("para", None), ("page", "2"), ("para", None)]
    assert _text(blocks[1]["runs"]) == "Ein Satz läuft" and blocks[1]["cont"] is False
    assert _text(blocks[3]["runs"]) == "weiter." and blocks[3]["cont"] is True


def test_with_a_sidecar_a_marker_it_does_not_know_stays_text(tmp_path):
    m = document_model(_master(tmp_path, "[p. 1]\n\nMidrash Tanhuma B 1 [p. 73, ed. Buber] ist Buchtext.\n",
                               labels=["1"]))
    assert _kinds(m) == [("page", "1"), ("para", None)]
    assert "[p. 73, ed. Buber]" in _text(m["blocks"][1]["runs"])


def test_a_pipe_table_is_a_table(tmp_path):
    m = document_model(_master(tmp_path, "| a | b | c |\n| --- | --- | --- |\n| 1 | 2 | 3 |\n"))
    table = m["blocks"][0]
    assert table["t"] == "table" and table["cols"] == 3
    assert [[_text(c) for c in row] for row in table["rows"]] == [["a", "b", "c"], ["1", "2", "3"]]


# the runs ------------------------------------------------------------------

def test_emphasis_escapes_and_an_underscore_inside_a_word(tmp_path):
    m = document_model(_master(tmp_path, "Die _Antiquitates_ und *Vita*, \\*Abbasid, snake_case.\n"))
    runs = m["blocks"][0]["runs"]
    assert [r["s"] for r in runs if r.get("i")] == ["Antiquitates", "Vita"]
    assert _text(runs) == "Die Antiquitates und Vita, *Abbasid, snake_case."


def test_a_note_anchor_sits_close_to_its_word(tmp_path):
    m = document_model(_master(tmp_path, "Ein Wort [^1] und mehr.\n\n[^1]: Die Note.\n"))
    runs = m["blocks"][0]["runs"]
    assert runs[0] == {"t": "text", "s": "Ein Wort"}
    assert runs[1] == {"t": "note", "id": 1}
    assert m["notes"]["1"] == {"printed": "1", "runs": [{"t": "text", "s": "Die Note."}]}


def test_greek_and_hebrew_get_a_language_of_their_own(tmp_path):
    m = document_model(_master(tmp_path, "Der λόγος καὶ ἀλήθεια und בְּרִית שָׁלוֹם hier.\n"))
    langs = [(r.get("lang"), r["s"]) for r in m["blocks"][0]["runs"]]
    assert ("el", "λόγος καὶ ἀλήθεια") in langs
    assert ("he", "בְּרִית שָׁלוֹם") in langs


def test_the_printed_number_comes_from_the_notes_sidecar_and_note_0_is_a_star(tmp_path):
    body = "Titel [^0] und Text [^1].\n\n[^0]: Dank.\n\n[^1]: Erste.\n"
    m = document_model(_master(tmp_path, body, notes={1: 195}))
    assert m["notes"]["1"]["printed"] == "195"
    assert m["notes"]["0"]["printed"] == "*"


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

def test_labels_count_the_pages_a_source_page_ran_over_to():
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

def test_a_master_is_set_with_the_source_page_numbers_as_pdf_labels(tmp_path):
    pytest.importorskip("typst")
    pypdf = pytest.importorskip("pypdf")
    from scriptor.typeset import typeset

    long = " ".join(["Ein Satz, der die Seite füllt und weiterläuft."] * 160)
    body = (f"[p. 1]\n\n# Kapitel\n\nKurz [^1].\n\n[p. 2]\n\n{long}\n\n[p. 3]\n\nEnde.\n\n"
            "[^1]: Eine Note.\n")
    out = tmp_path / "book.pdf"
    report = typeset(_master(tmp_path, body), out, "reference", size=10.5, title_page=False)
    reader = pypdf.PdfReader(str(out))
    labels = [reader.page_labels[i] for i in range(len(reader.pages))]
    assert labels[0] == "1" and labels[-1] == "3"
    assert labels[1:-1] == ["2a", "2b"] or labels[1:-1][:2] == ["2a", "2b"]
    assert report.overflow == ["2"]
    assert "Eine Note" in reader.pages[0].extract_text()
