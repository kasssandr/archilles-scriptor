"""Asking a vision model about lost footnote markers (extract/ask.py).

No test touches the network: the request goes to a stand-in that records it
and answers as the model would.
"""
import json

import pymupdf
import pytest

from scriptor.extract import ask
from scriptor.page import Box, Line, SourcePage, Span, dumps
from scriptor.reflow import witness as w


def _book(tmp_path, pages=3):
    pdf = tmp_path / "book.pdf"
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=400, height=600)
        page.insert_text((40, 80), "Text of the page with a note.", fontsize=11)
    doc.save(pdf)
    folder = tmp_path / "pages"
    folder.mkdir()
    for n in range(1, pages + 1):
        line = Line([Span("Text of the page with a note.", Box(40, 70, 200, 82), 11.0)],
                    Box(40, 70, 200, 82), 82.0)
        (folder / f"{n:08d}.json").write_text(dumps(SourcePage(n, [line], 400, 600)),
                                             encoding="utf-8")
    return pdf, folder


class Stand:
    """Answers like Gemini, and keeps what it was sent."""

    def __init__(self, answers):
        self.answers = answers
        self.sent = []

    def __call__(self, url, key, payload):
        self.sent.append((url, key, payload))
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(self.answers)}]}}]}


def test_one_request_for_every_page_numbered_and_stored(tmp_path):
    pdf, pages = _book(tmp_path)
    stand = Stand([
        {"image": 1, "note": 23, "before": "to", "word": "610", "after": "twenty"},
        {"image": 2, "note": 67, "before": "Vita", "word": "Columbani.", "after": "Further,"},
    ])
    found = ask.ask(pdf, pages, [(1, 23), (3, 67), (3, 68)], key="k", post=stand)
    assert found == 2 and len(stand.sent) == 1
    url, key, payload = stand.sent[0]
    assert key == "k" and "gemini" in url
    parts = payload["contents"][0]["parts"]
    images = [p for p in parts if "inline_data" in p]
    assert len(images) == 2                                    # pages 1 and 3
    assert "Image 2: footnote numbers 67, 68" in [p.get("text") for p in parts]
    stored = json.loads((pages / "image" / "asked.json").read_text(encoding="utf-8"))
    # image 2 is the second page sent: physical page 3
    assert {(a["page"], a["note"], a["word"]) for a in stored["answers"]} == {
        (1, 23, "610"), (3, 67, "Columbani.")}
    assert len(stored["questions"]) == 3


def test_what_was_asked_once_is_not_asked_again(tmp_path):
    pdf, pages = _book(tmp_path)
    ask.ask(pdf, pages, [(1, 23)], key="k", post=Stand([]))
    stand = Stand([])
    assert ask.ask(pdf, pages, [(1, 23)], key="k", post=stand) == 0
    assert stand.sent == []


def test_answers_that_were_not_asked_for_are_dropped(tmp_path):
    pdf, pages = _book(tmp_path)
    stand = Stand([
        {"image": 1, "note": 99, "word": "page"},              # not asked
        {"image": 5, "note": 23, "word": "page"},              # no such image
        {"image": 1, "note": 23, "word": "with a note"},       # not one word
        {"image": 1, "note": 23, "word": ""},
    ])
    assert ask.ask(pdf, pages, [(1, 23)], key="k", post=stand) == 0


def test_without_a_key_nothing_is_sent(tmp_path, monkeypatch):
    pdf, pages = _book(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    stand = Stand([])
    with pytest.raises(ask.AskUnavailable, match="GEMINI_API_KEY"):
        ask.ask(pdf, pages, [(1, 23)], post=stand)
    assert stand.sent == []


def test_stored_answers_become_placements(tmp_path):
    pdf, pages = _book(tmp_path)
    ask.ask(pdf, pages, [(1, 23)], key="k", post=Stand(
        [{"image": 1, "note": 23, "before": "to", "word": "610", "after": "twenty"}]))
    assert w.load_asked(pages) == {1: [w.Placement(23, "610", "to", "twenty", "23", "asked")]}


# --- the answers in the witness -----------------------------------------------

TEXT = "dated to 610 twenty years after his entry"


def _engine(word="610", sure="counted"):
    return {7: [w.Placement(23, word, "to", "twenty", "®", sure)]}


def _model(word="610"):
    return {7: [w.Placement(23, word, "to", "twenty", "23", "asked")]}


def test_the_model_alone_is_offered_not_placed():
    [cand] = w.ImageWitness({}, _model()).candidates(TEXT, 0, 23)
    assert cand.reason == "page-image-asked"
    assert cand.reason not in w.PLACED


def test_engine_and_model_naming_the_same_place_is_placed():
    [cand] = w.ImageWitness(_engine(), _model()).candidates(TEXT, 0, 23)
    assert cand.reason == "page-image-agreed" and cand.reason in w.PLACED


def test_engine_and_model_disagreeing_are_both_offered_as_unsure():
    cands = w.ImageWitness(_engine("years"), _model()).candidates(
        "dated to 610 twenty to years twenty after", 0, 23)
    assert len(cands) == 2
    assert {c.reason for c in cands} == {"page-image-unsure"}


def test_the_model_confirmed_by_the_number_the_layer_glued_on_is_placed():
    [cand] = w.ImageWitness({}, _model()).candidates("dated to 610.23 twenty", 0, 23)
    assert cand.reason == "page-image-agreed"
