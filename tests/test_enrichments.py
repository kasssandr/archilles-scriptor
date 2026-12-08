"""Enrichments of a text -- translations, corrigenda, addenda -- set as a
lettered series of notes, in the text or not at all (typeset/enrichments.py,
typeset/model.py)."""
import pytest

from scriptor.typeset import enrichments as ad
from scriptor.typeset.model import document_model

LONG = "*patricio et consulari et triumphali patre genitus*"
LONG_DE = "[Übers.: „Sohn eines Vaters, der Patricier, Consular und Triumphator war“]"


def test_an_addition_is_found_with_the_brackets_inside_it():
    text = "a *x y* [Übers.: „er tötete, [verderbt], Adlige“] b [Trad.: « c »]"
    found = ad.find(text)
    assert [text[f.start:f.end] for f in found] == [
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
    return {k: v for k, v in model["notes"].items() if v.get("enrichment")}


def test_a_long_addition_becomes_a_lettered_note_counted_through(tmp_path):
    body = (f"[p. 1]\n\nSo {LONG} {LONG_DE} und weiter σοφία [Übers.: „Weisheit“] hier.\n\n"
            f"Noch {LONG} {LONG_DE}.\n\n[p. 2]\n\nDann {LONG} {LONG_DE} am Ende [^1].\n\n"
            "[^1]: Eine Note mit *nobilis est* [Übers.: „ist adlig, und zwar von altem Haus“].\n")
    model = document_model(_master(tmp_path, body))
    added = _notes_of(model)
    assert [n["printed"] for n in added.values()] == ["a", "b", "c"]
    assert model["meta"]["lettered"] == 3
    runs = model["blocks"]
    text = str(runs)
    assert "Weisheit" in text and "Sohn eines Vaters" not in text
    # inside a note the addition stays where it is
    assert "ist adlig" in str(model["notes"]["1"]["runs"])


def test_inline_leaves_them_all_in_the_text(tmp_path):
    model = document_model(_master(tmp_path, f"[p. 1]\n\nSo {LONG} {LONG_DE} und.\n"),
                           enrichments="inline")
    assert not _notes_of(model) and "Sohn eines Vaters" in str(model["blocks"])
    with pytest.raises(ValueError):
        document_model(_master(tmp_path, "x\n"), enrichments="margin")


def test_the_note_sits_close_to_the_passage(tmp_path):
    model = document_model(_master(tmp_path, f"[p. 1]\n\nSo {LONG} {LONG_DE}, und.\n"))
    para = next(b for b in model["blocks"] if b["t"] == "para")
    i = next(k for k, r in enumerate(para["runs"]) if r["t"] == "note")
    assert para["runs"][i - 1]["s"].endswith("genitus")
    assert para["runs"][i + 1]["s"].startswith(",")


# ----- corrigenda and addenda, declared by the document (spec §4.9) ---------

DECLARED = ("Engl. Ausg.", "1912", "Nachtrag")


def test_a_declared_label_is_found_and_a_label_stands_for_what_begins_with_it():
    text = ("Im November [1912: Dezember] 63 [Engl. Ausg.: S. 33] und [Nachtrag S. 120: "
            "mehr [verderbt] hier] so [19120: nein] [Anm.: des Autors] [Übers.: „ja“]")
    found = ad.find(text, DECLARED)
    assert [(text[f.start:f.end], f.translation) for f in found] == [
        ("[1912: Dezember]", False), ("[Engl. Ausg.: S. 33]", False),
        ("[Nachtrag S. 120: mehr [verderbt] hier]", False), ("[Übers.: „ja“]", True)]
    # without the declaration a corrigendum is a bracket of the author's
    assert [text[f.start:f.end] for f in ad.find(text)] == ["[Übers.: „ja“]"]


def test_the_labels_come_from_the_metadata_field():
    assert ad.declared({"enrichments": "Engl. Ausg.; 1912 ;Nachtrag; ; 1912"}) == DECLARED
    assert ad.declared({}) == () and ad.declared(None) == ()


def test_a_corrigendum_is_measured_by_its_own_words():
    long = "Doch s. Syme, *JRS* 50, 1960, 13 ff."
    # a translation behind one italic word stays; a corrigendum there does not
    assert ad.short("der *nobilis*", long)
    assert not ad.short("der *nobilis*", long, translation=False)
    assert ad.short("der *nobilis*", "Dezember", translation=False)


ENRICHED = """---
title: Probe
language: de
enrichments: Engl. Ausg.; 1912; Nachtrag
---

[p. 1]

Im November [1912: Dezember] 63 heiratete er Scribonia. [Engl. Ausg.: Doch s. Syme, *JRS* 50, 1960, 13 ff.] Seine Söhne, so {long} {long_de} und des M. Servilius (Nr. 419 [Engl. Ausg.: s. Syme, *Hermes* 92, 1964, 411 f.]).

- M. Iuventius Laterensis [^1] [Engl. Ausg.: Praetor 51].
- [Engl. Ausg.: Faustus Cornelius Sulla, Quaestor 54, Sohn des Dictators.]

Der Autor schreibt [Anm.: dies bleibt] und [Handschr. *afficiat*].

[^1]: Vgl. [Engl. Ausg.: S. 33] und *nobilis est* [Übers.: „ist adlig, und zwar von altem Haus“].
""".format(long=LONG, long_de=LONG_DE)


def _flat(runs):
    return "".join(r.get("s", "") if r["t"] == "text" else "^" if r["t"] == "note" else ""
                   for r in runs)


def _texts(model, kind):
    return [_flat(b["runs"]) for b in model["blocks"] if b["t"] == kind]


def test_corrigenda_join_the_lettered_series_with_their_label(tmp_path):
    model = document_model(_master(tmp_path, ENRICHED))
    added = list(_notes_of(model).values())
    assert [n["printed"] for n in added] == ["a", "b", "c"]
    assert _flat(added[0]["runs"]).startswith("Engl. Ausg.: Doch s. Syme")
    assert _flat(added[1]["runs"]).startswith("„Sohn eines Vaters")
    para = _texts(model, "para")[0]
    # short ones stay, the long ones are notes at their place
    assert "November [1912: Dezember] 63" in para and "Scribonia.^ Seine" in para
    assert "Nr. 419^)." in para
    # a line of its own stays a line, a short one stays in its line
    assert _texts(model, "item") == ["M. Iuventius Laterensis^ [Engl. Ausg.: Praetor 51].",
                                     "[Engl. Ausg.: Faustus Cornelius Sulla, Quaestor 54, "
                                     "Sohn des Dictators.]"]
    # what is not declared is the author's
    assert "[Anm.: dies bleibt]" in _texts(model, "para")[1]
    assert model["meta"]["enrichments"] == {"mode": "notes", "translations": 2, "other": 6}


def test_the_reading_edition_leaves_them_all_out(tmp_path):
    model = document_model(_master(tmp_path, ENRICHED), enrichments="none")
    assert not _notes_of(model)
    para = _texts(model, "para")[0]
    assert para.startswith("Im November 63 heiratete er Scribonia. Seine Söhne")
    assert "genitus* und" not in para and "genitus und des M. Servilius (Nr. 419)." in para
    assert _texts(model, "item") == ["M. Iuventius Laterensis^."]
    note = _flat(model["notes"]["1"]["runs"])
    assert note == "Vgl. und nobilis est."
    everything = str(model["blocks"]) + str(model["notes"])
    assert "Engl. Ausg." not in everything and "Übers." not in everything
    assert "1912" not in everything and "[Anm.: dies bleibt]" in everything


def test_the_colophon_says_what_was_done_with_them():
    from scriptor.typeset.colophon import enrichments as note

    left_out = {"lettered": 0, "enrichments": {"mode": "none", "translations": 2, "other": 6}}
    assert "Übersetzungen und Korrigenda" in note(left_out, "de")
    assert "verbesserte Lesart ohne Kennzeichnung" in note(left_out, "de")
    assert "corrected reading stands unmarked" in note(left_out, "en")
    lettered = {"lettered": 3, "enrichments": {"mode": "notes", "translations": 2, "other": 6}}
    assert note(lettered, "de").startswith(" Übersetzungen und Korrigenda, die dem Text")
    assert "als Fußnoten mit Buchstaben" in note(lettered, "de")
    assert "als Noten mit Buchstaben" in note(lettered, "de", "notes")
    assert note(lettered, "en").startswith(" Translations and corrigenda added to the text are "
                                           "footnotes lettered a, b, c")
    only_tr = {"lettered": 3, "enrichments": {"mode": "notes", "translations": 3, "other": 0}}
    assert "kurze Wendungen" in note(only_tr, "de")
    assert "short phrases keep theirs" in note(only_tr, "en-GB")
    none = {"lettered": 0, "enrichments": {"mode": "none", "translations": 0, "other": 0}}
    assert note(none, "de") == "" and note(none, "en") == ""


def test_the_colophon_speaks_the_language_of_the_volume():
    from scriptor.typeset import colophon

    model = {"meta": {"master": "a.md", "lang": "fr", "format_version": "0.7.0", "flow": False},
             "blocks": []}
    assert colophon.pdf(model, "page_for_page").startswith("Set anew from the Scriptor master “a.md”")
    model["meta"]["lang"] = "de-AT"
    assert colophon.pdf(model, "extra").startswith("Neusatz aus dem Scriptor-Master „a.md“")
    assert "Zusatzseite (50a, 50b)" in colophon.pdf(model, "extra")
    model["meta"]["flow"] = True
    assert "am Rand, und ein Strich" in colophon.pdf(model, "page_for_page", marks="margin")
    assert "in eckigen Klammern im Text" in colophon.pdf(model, "page_for_page")
    assert colophon.docx(model, "en").startswith("Set as a Word document")


def test_the_option_has_its_new_name_and_keeps_the_old():
    from scriptor.cli import build_parser

    parser = build_parser()
    assert parser.parse_args(["epub", "x.md", "--enrichments", "none"]).enrichments == "none"
    assert parser.parse_args(["typeset", "x.md", "--additions", "inline"]).enrichments == "inline"


def test_the_colophon_cites_the_original():
    from scriptor.typeset.colophon import citation

    gelzer = {"authors": ["Matthias Gelzer"], "title": "Die Nobilität der Kaiserzeit (Studienfassung)",
              "journal": "Hermes 50 (1915), 395–415",
              "publisher": "Sonderabdruck, Weidmannsche Buchhandlung, Berlin 1915"}
    assert citation(gelzer, "de") == (
        "Original: Matthias Gelzer, Die Nobilität der Kaiserzeit, in: Hermes 50 (1915), 395–415.")
    assert citation(gelzer, "en") == (
        "Original: Matthias Gelzer, “Die Nobilität der Kaiserzeit,” Hermes 50 (1915), 395–415.")
    book = {"authors": ["Clifford Ando"], "title": "The Matter of the Gods",
            "place": "Berkeley", "publisher": "University of California Press", "year": "2008"}
    assert citation(book, "en") == (
        "Original: Clifford Ando, The Matter of the Gods (Berkeley: University of California Press, 2008).")
    assert citation(book, "de") == (
        "Original: Clifford Ando, The Matter of the Gods, Berkeley: University of California Press 2008.")
    article = {"authors": ["A. Bauer", "B. Cohn", "C. Dorn"], "title": "On Angels",
               "journal": "Religions 17", "published": "2026-04-21", "doi": "doi: 10.3390/rel17091092"}
    assert citation(article, "en") == ("Original: A. Bauer, B. Cohn, and C. Dorn, “On Angels,” "
                                       "Religions 17 (2026), https://doi.org/10.3390/rel17091092.")
    assert citation(article, "de").startswith("Original: A. Bauer/B. Cohn/C. Dorn, On Angels, in: ")
    assert citation({"authors": ["Anon"]}, "de") == ""


def test_a_translation_cites_the_original_by_its_own_title(tmp_path):
    from scriptor.typeset.colophon import citation
    from scriptor.typeset.model import document_model

    md = tmp_path / "t.md"
    md.write_text('---\ntitle: "Die Nobilität"\noriginal_title: "The Nobility"\nauthor: "A. Author"\n'
                  'year: "1969"\nlanguage: de\n---\n\n# Die Nobilität\n\nDer Text des Bandes, '
                  'wie ihn die Übersetzung bietet, in einem Satz.\n', encoding="utf-8")
    meta = document_model(md)["meta"]
    assert meta["title"] == "Die Nobilität"
    assert citation(meta["original"], meta["lang"]) == "Original: A. Author, The Nobility, 1969."
    md.write_text(md.read_text(encoding="utf-8").replace(
        "language: de\n", 'language: de\noriginal_language: en\ntranslated_with: "Translatio, m-1"\n'),
        encoding="utf-8")
    meta = document_model(md)["meta"]
    assert citation(meta["original"], meta["lang"]) == (
        "Original: A. Author, The Nobility, 1969. Übersetzung aus dem Englischen, KI-gestützt (Translatio, m-1).")


def test_the_colophon_says_a_translation_is_one():
    from scriptor.typeset.colophon import citation, translation

    o = {"authors": ["Idan Breier"], "title": "If You Are Not the King", "journal": "Religions 10 (2019)",
         "language": "en", "translated_with": "Translatio, gemini-3.8-flash"}
    assert citation(o, "de") == ("Original: Idan Breier, If You Are Not the King, in: Religions 10 (2019). "
                                 "Übersetzung aus dem Englischen, KI-gestützt (Translatio, gemini-3.8-flash).")
    assert translation(o, "en") == "Translated from English, with the help of AI (Translatio, gemini-3.8-flash)."
    assert translation({"language": "grc", "translator": "A. Person"}, "de") == \
        "Übersetzung aus dem Altgriechischen von A. Person."
    assert translation({"language": "xal"}, "fr") == "Translated from xal."
    assert translation({"language": "de"}, "de-AT") == ""           # not a translation
    assert citation({"language": "la", "translated_with": "X"}, "de") == "Übersetzung aus dem Lateinischen, KI-gestützt (X)."
