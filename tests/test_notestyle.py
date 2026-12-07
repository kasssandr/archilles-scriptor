"""Where a volume sets its note numbers against the punctuation, and where a
setting of it does (scriptor/notestyle.py)."""
import pytest

from scriptor import notestyle as ns
from scriptor.reflow.regions import render_metadata_block


def _text(form: str, n: int = 25) -> str:
    return " ".join(form.format(i=i) for i in range(1, n + 1))


# --- measuring ----------------------------------------------------------------

def test_a_volume_that_sets_after_the_punctuation():
    count = ns.measure(_text("Satz {i}. [^{i}] Weiter"))
    assert (count.after, count.before) == (25, 0)
    assert ns.classify(count) == "after"


def test_a_volume_that_sets_before_it_french_spacing_included():
    text = _text("la phrase [^{i}]. Suite") + " « une citation [^99] » ; puis [^100] ; fin"
    count = ns.measure(text)
    assert count.before == 27 and count.after == 0
    assert ns.classify(count) == "before"


def test_a_volume_that_does_both_is_german():
    text = _text("am Wort [^{i}]. Weiter", 10) + " " + _text("Satz. [^{i}] Weiter", 15)
    assert ns.classify(ns.measure(text)) == "german"


def test_hanging_references_and_too_few_anchors_say_nothing():
    text = _text("Satz {i}. [^{i}] Weiter")
    assert ns.classify(ns.measure(text, skip=set(range(1, 10)))) is None
    assert ns.describe(ns.measure("Satz. [^1] Weiter")) is None


def test_a_note_beside_a_word_counts_for_neither_side():
    count = ns.measure("das Wort [^1] mitten im Satz")
    assert (count.after, count.before, count.word) == (0, 0, 1)


def test_the_metadata_block_names_the_style_first():
    line = ns.describe(ns.measure(_text("Satz {i}. [^{i}] Weiter")))
    assert line.startswith("after (25 after punctuation, 0 before")
    block = render_metadata_block("scientific", note_style=line)
    assert "\nnote_style: after (" in block
    assert ns.declared({"note_style": line}) == "after"
    assert ns.declared({"note_style": "sideways"}) is None


# --- converting ---------------------------------------------------------------

def test_moved_behind_the_punctuation_and_the_closing_quote():
    assert ns.convert("la fin [^5]. Puis", "after") == "la fin. [^5] Puis"
    assert ns.convert("« la fin [^5] » ; puis", "after") == "« la fin » ; [^5] puis"
    assert ns.convert("ends [^5] [^6].", "after") == "ends. [^5] [^6]"


def test_moved_in_front_of_it():
    assert ns.convert("the end. [^5] Then", "before") == "the end [^5]. Then"
    assert ns.convert("the end.” [^5] Then", "before") == "the end [^5].” Then"


def test_an_abbreviation_is_no_sentence_end():
    assert ns.convert("vgl. [^5] dazu", "before") == "vgl. [^5] dazu"


def test_what_stands_beside_no_punctuation_is_left_alone():
    text = "das Wort [^1] mitten, im (Satz [^2]) und\n\n[^1]: Eine Note.\n"
    assert ns.convert(text, "after") == text
    assert ns.convert(text, "before") == text


def test_an_opening_quote_does_not_take_the_anchor_along():
    assert ns.convert("er sagte [^5] »so« dann", "after") == "er sagte [^5] »so« dann"


# --- deciding -----------------------------------------------------------------

@pytest.mark.parametrize("original,lang,expected", [
    ("german", "en", "after"),     # word references move behind the period
    ("after", "fr", "before"),
    ("before", "de", None),        # German allows both; which is which, only content says
    ("after", "de", None),
    ("before", "nl", None),        # Dutch allows both, as German does
    ("before", "pt", "after"),
    ("before", "la", None),        # Latin has no norm: the original's stays
    ("before", "tr", None),        # a language outside the catalogue: likewise
    ("german", "ru", "before"),
    ("after", "es", None),         # Spanish and Italian allow both
    ("before", "it", None),
    (None, "en", None),            # an older master: nothing to go by
])
def test_a_translation_keeps_the_original_unless_its_language_forbids_it(original, lang, expected):
    assert ns.resolve("auto", original, lang, translation=True) == expected


def test_an_untranslated_volume_keeps_its_own():
    assert ns.resolve("auto", "german", "en", translation=False) is None


def test_asked_for_it_is_set():
    assert ns.resolve("after", None, "fr", translation=False) == "after"
    assert ns.resolve("target", "after", "fr", translation=False) == "before"
    assert ns.resolve("target", "after", "de", translation=True) is None
    assert ns.resolve("target", "after", "es", translation=True) is None
    assert ns.resolve("original", "german", "en", translation=True) is None
    with pytest.raises(ValueError):
        ns.resolve("sideways", None, "en", translation=False)


def test_every_language_of_the_catalogue_has_a_norm_or_none_attested():
    from scriptor.languages import NOT_ATTESTED, SUPPORTED_LANGUAGES
    assert set(ns.NORMS) == set(SUPPORTED_LANGUAGES), (
        f"missing: {sorted(set(SUPPORTED_LANGUAGES) - set(ns.NORMS))}, "
        f"outside the catalogue: {sorted(set(ns.NORMS) - set(SUPPORTED_LANGUAGES))}")
    for lang, norm in ns.NORMS.items():
        assert norm is NOT_ATTESTED or norm in ns._ALLOWS, f"{lang}: {norm!r}"


# --- the form of the number -------------------------------------------------

@pytest.mark.parametrize("shapes,form", [
    ({ns.BRACKET: 40, ns.BARE: 2}, "parenthesis"),
    ({ns.PERIOD: 30, ns.BARE: 10, ns.BRACKET: 1}, "superscript"),
    ({ns.BRACKET: 20, ns.BARE: 20}, None),     # mixed: none named
    ({ns.BRACKET: 5}, None),                    # too few to tell
])
def test_the_form_is_measured_from_the_shapes_at_the_foot(shapes, form):
    assert ns.classify_form(shapes) == form


def test_the_form_is_declared_resolved_and_printed():
    line = ns.describe_form({ns.BRACKET: 40, ns.BARE: 2})
    assert line == 'parenthesis (40 of 42 notes numbered "1)")'
    assert ns.declared_form({"note_form": line}) == "parenthesis"
    assert ns.declared_form({}) is None
    assert ns.resolve_form("auto", "parenthesis") == "parenthesis"
    assert ns.resolve_form("auto", None) == "superscript"
    assert ns.resolve_form("superscript", "parenthesis") == "superscript"
    with pytest.raises(ValueError):
        ns.resolve_form("symbols", None)
    assert ns.printed_form("5", "parenthesis") == "5)"
    assert ns.printed_form("5", "superscript") == "5"
    assert ns.report_form({"original": "parenthesis", "set": "superscript"}) == [
        "Note numbers printed ¹ (the original prints ¹))"]
    assert ns.report_form({"original": None, "set": "superscript"}) == []
