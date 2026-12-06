"""Translations added to a text, set as a lettered series of notes
(typeset/additions.py, typeset/model.py)."""
import pytest

from scriptor.typeset import additions as ad
from scriptor.typeset.model import document_model

LONG = "*patricio et consulari et triumphali patre genitus*"
LONG_DE = "[Übers.: „Sohn eines Vaters, der Patricier, Consular und Triumphator war“]"


def test_an_addition_is_found_with_the_brackets_inside_it():
    text = "a *x y* [Übers.: „er tötete, [verderbt], Adlige“] b [Trad.: « c »]"
    found = ad.find(text)
    assert [text[s:e] for s, _c, e in found] == [
        "[Übers.: „er tötete, [verderbt], Adlige“]", "[Trad.: « c »]"]
    assert ad.find("an unclosed [Übers.: „so") == []
    assert ad.find("[Handschr. *afficiat*]") == []


@pytest.mark.parametrize("before,words", [
    ("die Haltung der *cultores mithrae*", 2),
    ("ein Wort σκηνόω/σκήνω", 2),
    ("Augustinus: « quod manu possit astringi »", 4),
    ("cited: “one two three four five”", 5),
    ("de quorum responsione fuerunt omnes gratulati.", None),
])
def test_the_passage_translated_is_what_ends_right_before(before, words):
    assert ad.passage_words(before) == words


def test_up_to_four_words_stay_in_the_text():
    assert ad.short("der *cultores mithrae*", "„Verehrer des Mithras“")
    assert not ad.short(f"so {LONG}", "„Sohn eines Vaters …“")
    # no passage to tell: the translation's own length decides
    assert ad.short("gratulati.", "„Weisheit“")


def test_letters_run_through_and_begin_again_after_the_last():
    assert [ad.letter(n) for n in (1, 2, 26, 27, 28)] == ["a", "b", "z", "a", "b"]
    assert [ad.letter(n, "ru") for n in (1, 2, 28, 29)] == ["а", "б", "я", "а"]
    assert ad.letter(3, "de") == "c"


def _master(tmp_path, body):
    path = tmp_path / "book.md"
    path.write_text(body, encoding="utf-8")
    return path


def _notes_of(model):
    return {k: v for k, v in model["notes"].items() if v.get("added")}


def test_a_long_addition_becomes_a_lettered_note_counted_through(tmp_path):
    body = (f"[p. 1]\n\nSo {LONG} {LONG_DE} und weiter σοφία [Übers.: „Weisheit“] hier.\n\n"
            f"Noch {LONG} {LONG_DE}.\n\n[p. 2]\n\nDann {LONG} {LONG_DE} am Ende [^1].\n\n"
            "[^1]: Eine Note mit *nobilis est* [Übers.: „ist adlig, und zwar von altem Haus“].\n")
    model = document_model(_master(tmp_path, body))
    added = _notes_of(model)
    assert [n["printed"] for n in added.values()] == ["a", "b", "c"]
    assert model["meta"]["additions"] == 3
    runs = model["blocks"]
    text = str(runs)
    assert "Weisheit" in text and "Sohn eines Vaters" not in text
    # inside a note the addition stays where it is
    assert "ist adlig" in str(model["notes"]["1"]["runs"])


def test_inline_leaves_them_all_in_the_text(tmp_path):
    model = document_model(_master(tmp_path, f"[p. 1]\n\nSo {LONG} {LONG_DE} und.\n"),
                           added="inline")
    assert not _notes_of(model) and "Sohn eines Vaters" in str(model["blocks"])
    with pytest.raises(ValueError):
        document_model(_master(tmp_path, "x\n"), added="margin")


def test_the_note_sits_close_to_the_passage(tmp_path):
    model = document_model(_master(tmp_path, f"[p. 1]\n\nSo {LONG} {LONG_DE}, und.\n"))
    para = next(b for b in model["blocks"] if b["t"] == "para")
    i = next(k for k, r in enumerate(para["runs"]) if r["t"] == "note")
    assert para["runs"][i - 1]["s"].endswith("genitus")
    assert para["runs"][i + 1]["s"].startswith(",")
