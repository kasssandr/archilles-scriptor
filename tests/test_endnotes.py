"""Endnotes (reflow/endnotes.py): the notes part read by its count, each note
hung on the page its marker stands on.

The cases are Meisel, *Der Mythus der herrschenden Klasse* (1962: printed
"[N]", notes "N Text" under "Zum N. Kapitel") and Van der Toorn, *Scribal
Culture* (2007: superscripts extracted as digits glued to their word, notes
"N. Text" under "1. Books That Are Not Books").
"""

from scriptor.reflow.core import Page, notes_sidecar
from scriptor.reflow.endnotes import apply_skeleton, bind, read_notes
from scriptor.reflow.headings import read_mark


def _stream(page, *lines):
    return [(page, ln) for ln in lines]


def _shape(part):
    return [(c.title, [n.number for n in c.notes]) for c in part.collections]


# --- read_notes ---------------------------------------------------------------

def test_the_count_opens_the_notes_and_a_head_opens_a_collection():
    part = read_notes(_stream(
        5, "ANMERKUNGEN", "Abkürzungen: TE = Teorica dei governi.",
        "Zur Einführung", "1 James Burnham, The Machiavellians, New York 1943.",
        "2 Isaac Deutscher, Russia in Transition, in: Dissent, II, 1955,",
        "S. 32.", "Zum 1. Kapitel", "1 Außer TE und EL: Dei rapporti fra il",
        "Parlamento, Palermo 1885.", "2 Gaetano Mosca and the Political Lessons."))
    assert _shape(part) == [("Zur Einführung", [1, 2]), ("Zum 1. Kapitel", [1, 2])]
    assert part.collections[0].notes[1].text.endswith("1955, S. 32.")
    assert [read_mark(s)[0] for s in part.skeleton[5]] == [
        "ANMERKUNGEN", "Abkürzungen: TE = Teorica dei governi.",
        "Zur Einführung", "Zum 1. Kapitel"]


def test_a_line_of_a_note_that_begins_with_1_starts_nothing():
    # "1 (1925)" continues note 3; the count goes on with 4.
    part = read_notes(_stream(
        1, "Zum 3. Kapitel", "1 TE, S. 53.", "2 A. a. O., S. 54.",
        "3 Siehe die Auflage von", "1 (1925), S. 12 ff.", "4 HK, S. 88."))
    assert _shape(part) == [("Zum 3. Kapitel", [1, 2, 3, 4])]
    assert part.collections[0].notes[2].text == "Siehe die Auflage von 1 (1925), S. 12 ff."


def test_a_head_the_ocr_reads_after_the_first_notes_is_the_collections():
    # Meisel p. 401: "1 Il Principe, Kap. XIX." / "Zum 4. Kapitel" / "2 …".
    part = read_notes(_stream(
        1, "Zum 3. Kapitel", "1 TE, S. 53.", "2 Politik, V. 4.",
        "3 Im Jahr 275 n. Chr. fiel die Wahl.",
        "1 Il Principe, Kap. XIX.", "Zum 4. Kapitel", "2 Das ist eine Anspielung."))
    assert [c.title for c in part.collections] == ["Zum 3. Kapitel", "Zum 4. Kapitel"]
    assert [n.number for n in part.collections[1].notes] == [1, 2]


def test_a_head_set_like_a_note_stands_over_its_first_note():
    # Van der Toorn: "1. Books That Are Not Books" directly over "1. From …",
    # and "2. Authorship in Antiquity" after the previous chapter's note 3.
    part = read_notes(_stream(
        2, "Notes", "Introduction", "1. See, e.g., Richard Elliot Friedman, Who Wrote the",
        "Bible? 2nd ed. (San Francisco: Harper, 1997).",
        "1. Books That Are Not Books", "1. From biblion, derived from biblos.",
        "2. 1 Macc 12:9 uses the expression ta biblia ta hagia.",
        "3. For an introduction to the subject, see Susan Niditch.",
        "2. Authorship in Antiquity", "1. So far as I have been able to ascertain.",
        "2. Charles Taylor, Sources of the Self."))
    assert _shape(part) == [("Introduction", [1]),
                            ("1. Books That Are Not Books", [1, 2, 3]),
                            ("2. Authorship in Antiquity", [1, 2])]
    assert read_mark(part.skeleton[2][0])[0] == "Notes"


def test_a_list_inside_a_note_is_not_the_count():
    # Meisel F.1: notes are "N Text", the list in it "N. Text".
    part = read_notes(_stream(
        1, "Zu den Folgerungen", "1 Zu Moscas Befürchtungen vgl. HK, S. 340. Nach Mannheim:",
        "1. Die Zahl der Eliten steige an;", "2. Wenn es zu viele Eliten gebe;",
        "2 Lawrence Dennis, The Dynamics of War.", "3 HK, S. 12.",
        "4 A. a. O., S. 13.", "5. Dorso, op. cit., S. 175 f.", "6 A. a. O., S. 174 f."))
    assert _shape(part) == [("Zu den Folgerungen", [1, 2, 3, 4, 5, 6])]
    assert "2. Wenn es zu viele" in part.collections[0].notes[0].text


# --- bind -----------------------------------------------------------------------

def _pages(*bodies):
    pages = []
    for i, body in enumerate(bodies):
        p = Page(num=i + 1, body_lines=list(body))
        p.label, p.index = str(i + 1), i + 1
        pages.append(p)
    return pages


def test_printed_markers_hang_their_notes_on_their_pages():
    pages = _pages(["Der Elitismus herrscht [1]. Und weiter [2]."],
                   ["Im Grunde [3]. Die Formel [ 1]."],
                   ["notes"])
    part = read_notes(_stream(2, "Zur Einführung", "1 Burnham.", "2 Deutscher.",
                              "3 Michels.", "Zum 1. Kapitel", "1 TE, S. 21."))
    apply_skeleton(pages, [2], part)
    bound = bind(pages, part, [0, 1])
    assert (bound.form, bound.found, bound.hanging) == ("printed", 4, 0)
    assert pages[0].footnotes == {1: "Burnham.", 2: "Deutscher."}
    assert pages[1].footnotes == {3: "Michels.", 1: "TE, S. 21."}
    assert pages[1].body_lines == ["Im Grunde [3]. Die Formel [1]."]
    assert pages[1].endnotes[1] == ("Zum 1. Kapitel", "3", 3)
    assert pages[2].notes_part and [read_mark(s)[0] for s in pages[2].body_lines] == [
        "Zur Einführung", "Zum 1. Kapitel"]


def test_glued_markers_are_set_off_and_numbers_of_the_text_left_alone():
    # "12:9" is a verse and "1997" a year; the markers are glued to words.
    pages = _pages(["Who wrote the Bible?1 See 1 Macc 12:9 in 1997.",
                    "a question of books.2 And of scribes,3 too."],
                   ["notes"])
    part = read_notes(_stream(1, "Introduction", "1. Friedman.", "2. Niditch.",
                              "3. Harris."))
    apply_skeleton(pages, [1], part)
    bound = bind(pages, part, [0])
    assert (bound.form, bound.found) == ("glued", 3)
    assert pages[0].body_lines == ["Who wrote the Bible? [1] See 1 Macc 12:9 in 1997.",
                                   "a question of books. [2] And of scribes, [3] too."]


def test_notes_no_marker_claims_stay_in_the_notes_part():
    # Klawans, Josephus: with its markers set free between spaces the walk
    # found none, and the 832 notes left their emptied pages for nowhere.
    pages = _pages(["Text without markers. 1 Here."], ["notes"])
    part = read_notes(_stream(1, "Notes", "1. Friedman.", "2. Niditch."))
    apply_skeleton(pages, [1], part)
    bound = bind(pages, part, [])
    assert (bound.form, bound.found, bound.unbound) == ("none", 0, 2)
    assert [read_mark(s)[0] for s in pages[1].body_lines] == [
        "Notes", "", "1 Friedman.", "2 Niditch."]
    assert pages[0].footnotes == {}


def test_a_section_number_is_no_marker():
    # Artificial Humanities: "2.1  Social Robots" and "2.6.1" number sections;
    # "1" after "2." is no note. The marker glued to "sounds." is.
    pages = _pages(["## 2.1  Social Robots: Hanson's Sophia",
                    "articulate sounds.1 Visible Speech",
                    "### 2.6.1  Linguistic Execution: Jonze"],
                   ["notes"])
    part = read_notes(_stream(1, "Chapter 2", "1. Bell, Visible Speech."))
    apply_skeleton(pages, [1], part)
    bound = bind(pages, part, [0])
    assert bound.found == 1
    assert pages[0].body_lines == ["## 2.1  Social Robots: Hanson's Sophia",
                                   "articulate sounds. [1] Visible Speech",
                                   "### 2.6.1  Linguistic Execution: Jonze"]


def test_a_lost_marker_hangs_on_the_page_of_the_next_found_one():
    pages = _pages(["Erstens [1]."], ["Zweitens ohne Marker."], ["Drittens [3]."],
                   ["notes"])
    part = read_notes(_stream(3, "Zum 1. Kapitel", "1 Eins.", "2 Zwei.", "3 Drei."))
    apply_skeleton(pages, [3], part)
    bound = bind(pages, part, [0, 1, 2])
    assert (bound.found, bound.hanging) == (2, 1)
    assert pages[2].footnotes == {2: "Zwei.", 3: "Drei."}


def test_the_next_collection_begins_at_a_1_followed_by_its_2():
    # A stray "[1]" inside chapter one's run (a quoted "[1]") does not end it.
    pages = _pages(["a [1] b [2] c [1] d [3]"], ["e [1] f [2]"], ["notes"])
    part = read_notes(_stream(2, "Zum 1. Kapitel", "1 A.", "2 B.", "3 C.",
                              "Zum 2. Kapitel", "1 D.", "2 E."))
    apply_skeleton(pages, [2], part)
    bind(pages, part, [0, 1])
    assert pages[0].footnotes == {1: "A.", 2: "B.", 3: "C."}
    assert pages[1].footnotes == {1: "D.", 2: "E."}


def test_the_sidecar_names_the_collection_and_the_page_a_note_is_printed_on():
    pages = _pages(["Der Elitismus [1]."], ["notes"])
    part = read_notes(_stream(1, "Zur Einführung", "1 Burnham."))
    apply_skeleton(pages, [1], part)
    bind(pages, part, [0])
    side = notes_sidecar([(1, pages[0], 1, False)], pages)
    assert side["notes"][0] == {
        "id": 1, "number": 1, "synthetic": False,
        "anchor": {"label": "1", "occurrence": 1, "position": 1},
        "collection": "Zur Einführung",
        "printed_on": {"label": "2", "occurrence": 1, "position": 2},
    }


def test_a_citation_by_book_and_chapter_holds_no_marker():
    # Fried, *Karl der Große* p. 85: Isidor "(14,1,1)" read as two markers 1
    # started the count again; every chapter after took the next one's notes.
    pages = _pages(["Erstens.1 Das Buch 14 setzte ein (14,1,1) und (2Tim 2,1).",
                    "Zweitens.2"], ["notes"])
    part = read_notes(_stream(1, "Zum 1. Kapitel", "1 Eins.", "2 Zwei."))
    apply_skeleton(pages, [1], part)
    bound = bind(pages, part, [0])
    assert (bound.found, bound.hanging) == (2, 0)
    assert pages[0].body_lines == [
        "Erstens. [1] Das Buch 14 setzte ein (14,1,1) und (2Tim 2,1).",
        "Zweitens. [2]"]


def test_a_marker_before_a_colon_is_a_marker():
    # Fried p. 261: "nach dem Maß der eigenen Seele2: Eine …". Without its 2
    # the collection never opened.
    pages = _pages(["Leo III.1 Karl war alt, nach dem Maß der Seele2: Eine Zeit."],
                   ["notes"])
    part = read_notes(_stream(1, "Zum 6. Kapitel", "1 Eins.", "2 Zwei."))
    apply_skeleton(pages, [1], part)
    bound = bind(pages, part, [0])
    assert bound.found == 2
    assert pages[0].footnotes == {1: "Eins.", 2: "Zwei."}


# --- notes parts that open in the middle of a page ----------------------------
# A collected volume sets each contribution's notes under its last paragraph:
# "Notes", the notes, then "References" (Geertz, Origins of Religion;
# Augoustakis, Fides in Flavian Literature).

def _main(pages):
    for p in pages:
        p.mode, p.region = "main", "main"
    return pages


def _lines_of(pages):
    from scriptor.reflow.endnotes import page_lines
    return lambda pos: page_lines(pages[pos], None)


def test_a_head_under_the_text_opens_a_part_that_runs_to_the_next_region():
    from scriptor.reflow.endnotes import apply_inline, inline_parts
    pages = _main(_pages(
        ["The gods arose.1 And then", "the rituals.2 The end.", "Notes",
         "1. Guthrie (1980).", "2. See Jensen (2002) and", "Geertz (2008a).",
         "References", "Guthrie, S. 1980. A Cognitive Theory."]))
    parts = inline_parts(pages, set(), _lines_of(pages))
    assert parts == [{0: (2, 6)}]
    stream = [(0, ln) for ln in pages[0].body_lines[2:6]]
    part = read_notes(stream)
    apply_inline(pages, parts[0], part, _lines_of(pages))
    bound = bind(pages, part, [0])
    assert (bound.found, bound.hanging) == (2, 0)
    body = [read_mark(s)[0] for s in pages[0].body_lines]
    assert body[:2] == ["The gods arose. [1] And then", "the rituals. [2] The end."]
    assert body[2:] == ["References", "Guthrie, S. 1980. A Cognitive Theory."]
    assert part.collections[0].notes[1].text == "See Jensen (2002) and Geertz (2008a)."


def test_the_part_runs_on_to_a_page_that_opens_the_note_expected():
    # Fides p. 38: note 7 runs on for some lines before "8 It is worth …".
    from scriptor.reflow.endnotes import inline_parts
    pages = _main(_pages(
        ["Text.", "Notes", "1 One.", "2 Two, which runs"],
        ["on over the page.", "3 Three.", "References", "A. 2001."],
        ["# Next Chapter", "3 Grounds of faith are many."]))
    assert inline_parts(pages, set(), _lines_of(pages)) == [{0: (1, None), 1: (0, 2)}]


def test_no_part_without_its_first_note_or_on_a_page_already_taken():
    from scriptor.reflow.endnotes import inline_parts
    pages = _main(_pages(["We take notes", "Notes", "are kept in a book."],
                         ["Notes", "1 One."]))
    assert inline_parts(pages, {1}, _lines_of(pages)) == []
    # the singular counts here, where note 1 follows
    pages = _main(_pages(["Text.", "Note", "1. Hames (2000) found it."]))
    assert inline_parts(pages, set(), _lines_of(pages)) == [{0: (1, None)}]


def test_the_part_reaches_into_the_small_type_cut_below():
    # Fides p. 104: the head and the notes went into the block cut by type size.
    from scriptor.reflow.endnotes import apply_inline, inline_parts, page_lines
    pages = _main(_pages(["most faithful of epics."]))
    pages[0].footnotes = {72: "bogus"}
    block = ["NOTES", "Many thanks to the editors.", " 1 See Zissos.", " 2 Ibid."]
    lines_of = lambda pos: page_lines(pages[pos], block)
    parts = inline_parts(pages, set(), lines_of)
    assert parts == [{0: (1, None)}]
    part = read_notes([(0, ln) for ln in lines_of(0)[1:]])
    apply_inline(pages, parts[0], part, lines_of)
    assert pages[0].footnotes == {}
    # the note of thanks not lifted (no lift_unnumbered here): the head stays over it
    assert pages[0].body_lines == ["most faithful of epics.", "NOTES", "",
                                   "Many thanks to the editors."]


def test_a_number_the_text_layer_split_is_joined_where_the_count_expects_it():
    part = read_notes(_stream(1, *[f"{n} Note {n}." for n in range(1, 10)],
                              "1 0 Boyle 2008: 1 67.", "1 1  On the riot, see",
                              "1 982: 38–52.", "1 2 See Lucan."))
    assert _shape(part) == [(None, list(range(1, 13)))]
    assert part.collections[0].notes[10].text == "On the riot, see 1 982: 38–52."


def test_a_split_marker_and_a_colon_before_a_quotation_are_found():
    pages = _pages(["One.1 Two.2 Three.3 Four.4 Five.5 Six.6 Seven.7 Eight.8",
                    "Nine.9 the tyrant1 0 and Thessander:1 1 nec quantum.",
                    "See Joh 12:9."], ["notes"])
    part = read_notes(_stream(1, *[f"{n} Note {n}." for n in range(1, 12)]))
    apply_skeleton(pages, [1], part)
    assert bind(pages, part, [0]).found == 11
    assert "tyrant [10] and Thessander: [11] nec" in pages[0].body_lines[1]
    assert pages[0].body_lines[2] == "See Joh 12:9."


def test_a_collection_whose_first_marker_is_lost_begins_at_its_second():
    # Fides: "contexts.” 1 His" sets the 1 apart, where no glued marker is read.
    pages = _pages(["outside familial contexts.” 1 His pairing.2 Then.3 And.4"], ["notes"])
    part = read_notes(_stream(1, "1 Pomeroy.", "2 Text.", "3 Passage.", "4 More."))
    apply_skeleton(pages, [1], part)
    bound = bind(pages, part, [0])
    assert (bound.found, bound.hanging) == (3, 1)


def test_a_note_of_thanks_becomes_note_0_on_the_page_of_the_title():
    from scriptor.reflow.endnotes import apply_inline, inline_parts, lift_unnumbered
    pages = _main(_pages(["# Women’s Fides", "In a discussion of fides.1 Then"],
                         ["it binds.2 The end.", "NOTES", "My thanks to the editors",
                          "for their comments.", "1 Pomeroy 2010b: 61.", "2 Ibid."]))
    parts = inline_parts(pages, set(), _lines_of(pages))
    stream = [(1, ln) for ln in pages[1].body_lines[1:]]
    part = read_notes(stream)
    lift_unnumbered(part)
    assert [n.number for n in part.collections[0].notes] == [0, 1, 2]
    assert part.collections[0].notes[0].text == "My thanks to the editors for their comments."
    apply_inline(pages, parts[0], part, _lines_of(pages))
    bound = bind(pages, part, [0, 1])
    assert (bound.found, bound.hanging) == (2, 0)
    assert pages[0].footnotes[0].startswith("My thanks")
    # nothing is left under the head: it goes with its notes
    assert [read_mark(s)[0] for s in pages[1].body_lines] == ["it binds. [2] The end."]


def test_what_stands_before_note_1_of_many_collections_stays():
    from scriptor.reflow.endnotes import lift_unnumbered
    # Meisel: an abbreviation over a notes part of several chapters
    part = read_notes(_stream(5, "ANMERKUNGEN", "Abkürzungen: TE = Teorica dei governi.",
                              "Zur Einführung", "1 Burnham.", "2 Deutscher.",
                              "Zum 1. Kapitel", "1 TE, S. 21.", "2 Ebd."))
    lift_unnumbered(part)
    assert all(n.number > 0 for c in part.collections for n in c.notes)
    # and a line that closes no sentence is no note
    part = read_notes(_stream(1, "Notes", "Annals 1–6 Annals 11–12", "1 See Ash.", "2 Ibid."))
    lift_unnumbered(part)
    assert [n.number for n in part.collections[0].notes] == [1, 2]
