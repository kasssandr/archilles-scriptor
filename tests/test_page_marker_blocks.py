"""A page that turns between two blocks has its marker as a block of its own.

Spec §4.2 (0.7.0): where a page break falls between blocks -- two paragraphs,
a heading and the text it opens -- the marker stands on a line of its own in
front of the block that opens the page. Where the break falls inside a
paragraph, the marker stays in the running text. A heading never stands in
front of the marker of its own page.

Before 0.7.0 the marker opened the following paragraph on the same line, and a
heading opening a page stood in front of it; every consumer had to know that
the marker after a heading addressed the heading as well.
"""

from scriptor.reflow.confidence import pages_in_force
from scriptor.reflow.core import Page, reconstruct_body


def _page(label, lines, **kw):
    return Page(num=int(label), label=label, body_lines=list(lines), mode="main", **kw)


def _blocks(pages, threshold=40):
    paras, fns, _occ, levels = reconstruct_body(pages, threshold)
    return list(zip(paras, levels)), fns


def test_a_page_opening_with_a_paragraph_has_its_marker_on_a_line_of_its_own():
    blocks, _ = _blocks([
        _page("1", ["Ein Absatz endet hier mit einem Punkt."]),
        _page("2", ["Der naechste Absatz beginnt auf der Folgeseite."]),
    ])
    assert [b for b, _lvl in blocks] == [
        "[p. 1]",
        "Ein Absatz endet hier mit einem Punkt.",
        "[p. 2]",
        "Der naechste Absatz beginnt auf der Folgeseite.",
    ]


def test_a_heading_opening_a_page_stands_after_the_marker():
    blocks, _ = _blocks([
        _page("1", ["Ein Absatz endet hier mit einem Punkt."]),
        _page("2", ["3.4. Probleme um Welf VI.",
                    "Die Frage nach dem Erbe stellte sich erst spaet."]),
    ])
    assert blocks[2:] == [
        ("[p. 2]", 0),
        ("3.4. Probleme um Welf VI.", 2),
        ("Die Frage nach dem Erbe stellte sich erst spaet.", 0),
    ]


def test_a_heading_at_the_foot_of_a_page_keeps_the_marker_of_the_next_page_behind_it():
    # The heading is printed on page 1, its text begins on page 2: the marker
    # must not be pulled in front of a heading that belongs to the page before.
    blocks, _ = _blocks([
        _page("1", ["Ein Absatz endet hier mit einem Punkt.",
                    "3.4. Probleme um Welf VI."]),
        _page("2", ["Die Frage nach dem Erbe stellte sich erst spaet."]),
    ])
    assert blocks == [
        ("[p. 1]", 0),
        ("Ein Absatz endet hier mit einem Punkt.", 0),
        ("3.4. Probleme um Welf VI.", 2),
        ("[p. 2]", 0),
        ("Die Frage nach dem Erbe stellte sich erst spaet.", 0),
    ]


def test_a_confirmed_chapter_start_stands_after_the_marker():
    blocks, _ = _blocks([
        _page("1", ["Ein Absatz endet hier mit einem Punkt."]),
        _page("2", ["Der Text des Kapitels beginnt hier."], heading="Zweites Kapitel"),
    ])
    assert blocks[2:] == [
        ("[p. 2]", 0),
        ("Zweites Kapitel", 1),
        ("Der Text des Kapitels beginnt hier.", 0),
    ]


def test_a_page_break_inside_a_paragraph_stays_in_the_running_text():
    blocks, _ = _blocks([
        _page("1", ["Ein Absatz, der ueber das Ende der Seite hinaus"]),
        _page("2", ["weiterlaeuft und erst hier endet."]),
    ], threshold=10)
    assert [b for b, _lvl in blocks] == [
        "[p. 1]",
        "Ein Absatz, der ueber das Ende der Seite hinaus [p. 2] weiterlaeuft und erst hier endet.",
    ]


def test_notes_of_a_page_without_text_hang_in_front_of_the_next_marker():
    # A page of nothing but notes parks them for what follows. Their synthetic
    # anchors belong immediately before the next page's marker (spec §4.3,
    # rule 2) -- on their own page, not behind the marker on the next one.
    from scriptor.reflow.core import render_book

    pages = [
        Page(num=1, label="1", body_lines=[], footnotes={1: "Eine Note ohne Anker."},
             mode="main"),
        _page("2", ["Der Text der Folgeseite steht hier [1] und endet."],
              footnotes={1: "Die Note der Folgeseite."}),
    ]
    blocks, fns = _blocks(pages)
    assert blocks[0] == ("[p. 2]", 0)
    assert list(fns[0].values()) == ["Eine Note ohne Anker."]
    assert list(fns[1].values()) == ["Die Note der Folgeseite."]
    out, _audit = render_book(pages, threshold=10, fmt="md")
    body = out.split("\n\n[^1]:")[0]
    assert body.split("\n\n")[:2] == ["[^1] [p. 2]", "Der Text der Folgeseite steht hier [^2] und endet."]


def test_a_paragraph_opening_with_a_hash_is_escaped_not_a_heading():
    # Wolf's contents: the text itself opens with "#". Behind a marker on the
    # same line it never read as a heading; on a line of its own it would.
    from scriptor.reflow.core import render_book

    out, _audit = render_book([_page("16", ["# 9 Zur Kontroverse ... 407 # 10 Ein Kampf ... 417"])],
                              threshold=10, fmt="md")
    assert "[p. 16]\n\n\\# 9 Zur Kontroverse" in out
    assert "\n# 9" not in out


def test_the_structure_sidecar_reads_the_heading_pages_of_the_new_form():
    # The reflow builds the structure from the body before the metadata block
    # exists, so the reader must be told the version it writes: a heading on
    # page 2 followed by the marker of page 3 stands on page 2.
    from scriptor.document import structure_of_master
    from scriptor.reflow.regions import FORMAT_VERSION
    from scriptor.structure import SchemeTable

    body = "[p. 2]\n\n# Kapitel am Fuß\n\n[p. 3]\n\nText.\n"
    new = structure_of_master(body, [(1, "Kapitel am Fuß")], SchemeTable([]),
                              format_version=FORMAT_VERSION)
    old = structure_of_master(body, [(1, "Kapitel am Fuß")], SchemeTable([]))
    assert [n.page for n in new.headings] == ["2"]
    assert [n.page for n in old.headings] == ["3"]


def test_the_page_in_force_reaches_paragraphs_without_a_marker_of_their_own():
    paras = ["[p. 1]", "Erster Absatz.", "Zweiter Absatz [p. 2] mit Umbruch.",
             "Dritter Absatz.", "[p. 3]", "Vierter Absatz."]
    assert pages_in_force(paras) == ["", "1", "1", "2", "2", "3"]
