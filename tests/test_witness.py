"""The page image as a witness for lost footnote markers (reflow/witness.py).

Built on measured lines, so no test needs Tesseract: a line is drawn here glyph
by glyph, as hOCR with ``hocr_char_boxes`` reports it.
"""
from collections import Counter

from scriptor.page import Box, Glyph, Line, SourcePage, Span
from scriptor.reflow import decisions as dec
from scriptor.reflow import witness as w
from scriptor.reflow.confidence import GlyphEvidence
from scriptor.reflow.core import Page, render_book

BASE, XH, WIDTH = 100.0, 5.0, 4.0


def _line(text: str, size: float = 10.0) -> Line:
    """A measured line. ``^`` raises the characters after it up to the next
    space: a note number set above the line."""
    spans, glyphs, x = [], [], 10.0
    words = text.split(" ")
    for i, word in enumerate(words):
        start, raised = x, False
        for ch in word:
            if ch == "^":
                raised = True
                continue
            if raised:
                box = Box(x, BASE - 1.8 * XH, x + WIDTH, BASE - 0.8 * XH)
            elif ch.isupper() or ch.isdigit():
                box = Box(x, BASE - 1.4 * XH, x + WIDTH, BASE)
            else:
                box = Box(x, BASE - XH, x + WIDTH, BASE)
            glyphs.append(Glyph(ch, box))
            x += WIDTH
        plain = word.replace("^", "")
        spans.append(Span(plain + (" " if i < len(words) - 1 else ""),
                          Box(start, BASE - 1.8 * XH, x, BASE), size))
        x += WIDTH
    return Line(spans, Box(10.0, BASE - 2 * XH, x, BASE), BASE, None, glyphs)


def _page(*lines: str) -> SourcePage:
    return SourcePage(index=7, lines=[_line(t) for t in lines])


# --- 1. where: raised marks ---------------------------------------------------

def test_a_raised_mark_is_found_behind_its_word_whatever_it_was_read_as():
    marks = w.raised_marks(_page("the battle was lost in the realm,^®° and the king fled"))
    assert marks == [w.Mark("realm,", "the", "and", "®°")]


def test_a_mark_set_as_a_word_of_its_own_belongs_to_the_word_before():
    marks = w.raised_marks(_page("which can be dated to 610 ^23 twenty years later"))
    assert marks == [w.Mark("610", "to", "twenty", "23")]


def test_an_apostrophe_is_not_a_mark():
    assert w.raised_marks(_page("in the life of Jonas^’ description of the abbot")) == []


def test_notes_set_smaller_than_the_text_are_not_searched():
    page = _page("the battle was lost in the realm,^12 and the king fled",
                 "and the bishops were there as well and saw it all")
    small = _line("12 See the annals of the year in question^3 here", size=7.0)
    page.lines.append(small)
    assert [m.read for m in w.raised_marks(page)] == ["12"]


# --- 2. which: pairing --------------------------------------------------------

def _mark(after, read):
    return w.Mark(after, "", "", read)


def test_a_raised_one_read_as_exclamation_mark_is_a_one():
    assert w.number_of("!9") == 19 and w.number_of("!!") == 11
    assert w.number_of("®°") is None


def test_half_a_reading_leans_and_says_nothing_without_a_digit():
    assert w.agrees("®8", 68) is True
    assert w.agrees("®8", 67) is False
    assert w.agrees("°°", 53) is None
    assert w.agrees("®8", 168) is None          # three digits are not two glyphs


def test_pairing_reads_counts_and_doubts():
    marks = [_mark("alpha", "!7"), _mark("beta", "®°"), _mark("gamma", "!9")]
    placed = {p.num: p.sure for p in w.pair(marks, [17, 18, 19])}
    # 17 and 19 read; 18 lies between them, one mark for one number
    assert placed == {17: "read", 18: "counted", 19: "read"}


def test_one_misread_digit_does_not_shift_the_pairing():
    marks = [_mark("alpha", "91"), _mark("beta", "92"), _mark("gamma", "23"), _mark("delta", "94")]
    placed = {p.num: (p.after, p.sure) for p in w.pair(marks, [91, 92, 93, 94])}
    assert placed[93] == ("gamma", "counted")
    assert placed[94] == ("delta", "read")


def test_a_number_the_text_layer_shows_behind_the_word_anchors_but_is_not_read():
    marks = [_mark("monastery.", "®")]
    placed = w.pair(marks, [16], layer_text="for the monastery.16 In the year")
    assert [(p.num, p.sure) for p in placed] == [(16, "counted")]


# --- 3. where in the text: candidates -----------------------------------------

def _witness(*placements):
    return w.ImageWitness({7: list(placements)})


def test_the_candidate_stands_behind_the_word_and_its_punctuation():
    wit = _witness(w.Placement(5, "Brunhild's", "of", "The", "5", "counted"))
    text = "in the aftermath of Brunhild's fall, of Brunhild's. The council"
    [cand] = wit.candidates(text, 100, 5)
    assert cand.span == (100 + text.index(". The") + 1,) * 2
    assert cand.reason == "page-image-counted" and cand.shown == "5"


def test_a_word_found_twice_without_its_neighbours_gives_no_candidate():
    wit = _witness(w.Placement(5, "Augustine", "", "", "®", "counted"))
    assert wit.candidates("in Augustine we find, clearly Augustine. Then", 0, 5) == []


def test_a_number_needs_both_neighbours():
    wit = _witness(w.Placement(23, "610", "to", "twenty", "23", "unsure"))
    text = "dated to 610 - twenty years, in 610 twenty"
    assert wit.candidates(text, 0, 23) == []
    text = "dated to 610 twenty years, in 610 more"
    [cand] = wit.candidates(text, 0, 23)
    assert cand.span == (text.index(" twenty"),) * 2


def test_the_number_the_layer_glued_on_is_replaced_and_confirms_the_reading():
    wit = _witness(w.Placement(93, "613.", "in", "By", "®", "unsure"))
    text = "probably in 613.93 By then"
    [cand] = wit.candidates(text, 0, 93)
    assert text[cand.span[0]:cand.span[1]] == "93"
    assert cand.reason == "page-image-read"


def test_another_number_glued_on_means_the_mark_is_not_this_notes():
    wit = _witness(w.Placement(93, "613.", "in", "By", "®", "counted"))
    assert wit.candidates("probably in 613.21 By then", 0, 93) == []


def test_never_inside_a_word():
    wit = _witness(w.Placement(82, "ov", "the", "the", "e", "unsure"))
    assert wit.candidates("During the logomachy over the ideas", 0, 82) == []


# --- placement in the reflow --------------------------------------------------

def _pages():
    """Footnote 2's marker is lost: nothing in the text layer stands for it."""
    p1 = Page(1, ["Anfang [1] dann das Werk weiter [3] und es laeuft"],
              {1: "eins-1", 2: "eins-2", 3: "eins-3"}, mode="main")
    p2 = Page(2, ["weiter mit [5] und noch [6] am Ende."],
              {5: "zwei-5", 6: "zwei-6"}, mode="main")
    return [p1, p2]


def _render(sure, decisions):
    ev = GlyphEvidence(Counter())
    ev.witness = _witness(w.Placement(2, "Werk", "das", "weiter", "2", sure))
    out, _ = render_book(_pages(), threshold=10, fmt="md", decisions=decisions, evidence=ev)
    return out


def test_a_number_the_image_reads_is_placed_without_a_decision():
    d = dec.Decisions()
    assert "das Werk [^2] weiter" in _render("read", d)
    assert d.witnessed == [("1", 2)] and d.applied == []


def test_a_counted_mark_waits_for_a_decision():
    d = dec.Decisions()
    out = _render("counted", d)
    assert "das Werk weiter [^2] [^3]" in out      # still the hanging reference
    assert d.witnessed == []
    assert "das Werk [^2] weiter" in _render("counted", dec.Decisions(accepted={("1", 2): 1}))


def test_a_word_opening_its_line_may_end_a_divided_word():
    """On the image "titu-" ends one line and "lus,¹¹⁸" opens the next; the text
    joined them, and its layer read the number as "ii8"."""
    wit = _witness(w.Placement(118, "lus,", "", "der", "!*", "counted"))
    text = "als auch der titulus,ii8 der ursprünglich"
    [cand] = wit.candidates(text, 0, 118)
    assert text[cand.span[0]:cand.span[1]] == "ii8"
    assert cand.reason == "page-image-read"
    # not where the line did not open with it
    wit = _witness(w.Placement(118, "lus,", "titu", "der", "!*", "counted"))
    assert wit.candidates(text, 0, 118) == []


def test_part_of_the_number_glued_on_neither_confirms_nor_rules_out():
    wit = _witness(w.Placement(26, "clementia,", "verbundene", "ebenso", "?*", "counted"))
    text = "die verbundene clementia,2 ebenso wie"
    [cand] = wit.candidates(text, 0, 26)
    assert text[cand.span[0]:cand.span[1]] == "2"
    assert cand.reason == "page-image-counted"
