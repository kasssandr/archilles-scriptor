"""Each heading carries its signs for and against; no single sign decides."""

import json
from types import SimpleNamespace

from scriptor.reflow.core import _heading_evidence
from scriptor.structure import Node, Structure, SchemeTable, Witness, render_structure_sidecar


def _signs(text, **kw):
    args = dict(marked=False, placed=None, page=SimpleNamespace(label="17"),
                page_top=False, after_blank=False, above="A sentence ends here.")
    args.update(kw)
    return {(w.source, w.against) for w in _heading_evidence(text, **args)}


def test_typography_and_place_speak_for_it():
    s = _signs("Einleitung", marked=True, page_top=True, after_blank=True)
    assert {("typography", False), ("page-top", False), ("recto", False),
            ("after-blank", False)} <= s


def test_a_numbered_line_is_a_weaker_witness_than_type():
    assert ("numbered-line", False) in _signs("9. In Ausnahmefällen")


def test_signs_against():
    assert ("punctuation", True) in _signs(") for these Trachonitans")
    assert ("punctuation", True) in _signs("9. In Ausnahmefällen – nämlich für die Könige,")
    assert ("runs-on", True) in _signs("Zweiter Teil", above="und dann kam er")


def test_a_full_stop_or_question_mark_is_no_sign_against():
    assert not any(a for _, a in _signs("Was ist ein Adliger?"))
    assert not any(a for _, a in _signs("Die Quellen."))


def test_a_placed_heading_adds_no_type_witness():
    assert not any(src in ("typography", "numbered-line")
                   for src, _ in _signs("Einleitung", placed=1, marked=True))


def test_the_sidecar_keeps_the_sign_against():
    node = Node(depth=1, title="for these", sources=[
        Witness("typography", "set apart"), Witness("punctuation", "opens with )", against=True)])
    js, txt = render_structure_sidecar(
        Structure(chapter_level=1, schemes=SchemeTable([]), headings=[node]), "book.md")
    payload = json.loads(js)
    assert payload["evidence"] == 1
    assert payload["headings"][0]["sources"][1]["against"] is True
    assert "typography, −punctuation" in txt


def test_what_bears_a_chapter():
    from scriptor.structure import bears_chapter

    def node(*sources):
        return Node(depth=1, title="t", sources=[
            Witness(s.lstrip("-"), "", against=s.startswith("-")) for s in sources])
    assert bears_chapter(node("contents"))
    assert bears_chapter(node("outline", "-runs-on"))          # a strong witness outweighs a sign
    assert bears_chapter(node("typography", "page-top"))       # two weak ones together
    assert not bears_chapter(node("typography"))
    assert not bears_chapter(node("typography", "page-top", "-punctuation"))
    assert not bears_chapter(node())


def test_a_page_of_numbered_lines_is_a_list():
    from scriptor.reflow.core import _numbered_list
    assert not _numbered_list(["3. Die Quellen", "Der Text beginnt hier und geht weiter."])
    assert _numbered_list(["2. AELIANUS. Christ aus Reims", "Sohn des Paulus.",
                           "3. AEONIUS. Aus vornehmem Geschlecht", "im Gebiet von Chalon."])


def test_a_short_title_among_short_sections_stays():
    from scriptor.reflow.core import _short_title
    assert _short_title("3. Die Herkunft Idas von Elsdorf", 90)
    assert not _short_title("14. Kroll, pp. 24, 25, 33.", 90)
    assert not _short_title("2. AELIANUS. Christ aus Reims, Sohn des vir praesidialis Paulus und", 70)
