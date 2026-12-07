"""The front matter runs to the imprint, and its lines stay lines."""

from scriptor.reflow.core import Page, assign_modes, imprint_page, render_frontmatter

PROSE = ["AMONG the many steps taken by Abdal-malik (691-705), the fifth of the Ommayad"] * 12
# A series page lists the series' titles, each as wide as a line of text.
SERIES = ["I Art and Ceremony in Late Antiquity, by Sabine G. MacCormack, and more of it"] * 12
IMPRINT = [
    "University of California Press",
    "Berkeley and Los Angeles, California",
    "© 2008 by",
    "The Regents of the University of California",
    "Library of Congress Cataloging-in-Publication Data",
    "isbn 978-0-520-25083-3 (cloth : alk. paper)",
    "Manufactured in the United States of America",
]


def _pages(*bodies):
    return [Page(num=-1, body_lines=list(b), index=i + 1) for i, b in enumerate(bodies)]


def test_a_series_page_in_front_of_the_imprint_does_not_end_the_front_matter():
    pages = _pages(["the matter of the gods"], SERIES, IMPRINT, PROSE, PROSE, *[PROSE] * 40)
    assign_modes(pages)
    assert [p.mode for p in pages[:5]] == ["frontmatter"] * 3 + ["main", "main"]


def test_without_an_imprint_the_series_page_still_ends_it():
    pages = _pages(["the matter of the gods"], SERIES, PROSE, *[PROSE] * 40)
    assign_modes(pages)
    assert [p.mode for p in pages[:3]] == ["frontmatter", "main", "main"]


def test_an_articles_first_page_with_its_copyright_line_is_no_imprint():
    first = PROSE + ["© 2005 by The University of Chicago. All rights reserved."]
    pages = _pages(first, *[PROSE] * 40)
    assert imprint_page(pages, len(PROSE[0]), 4) is None
    assign_modes(pages)
    assert pages[0].mode == "main"


def test_a_german_imprint_set_as_a_paragraph_is_one():
    cip = ["Bibliografische Information der Deutschen Nationalbibliothek: Die Deutsche Natio",
           "nalbibliothek verzeichnet diese Publikation in der Deutschen Nationalbibliogra-",
           "fie. ISBN 978-3-8053-4600-1. Alle Rechte vorbehalten. Printed in Germany. Und so"] * 4
    pages = _pages(["Titel"], cip, *[PROSE] * 40)
    assert imprint_page(pages, len(PROSE[0]), 4) == 1


def test_two_things_joined_across_a_wide_gap_become_two_lines():
    page = Page(num=-1, body_lines=["The Joan Palevsky                 Imprint in Classical Literature",
                                    "    In honor of beloved Virgil—"], index=1, label="i")
    assert render_frontmatter([page]) == [
        "[p. i]\n\nThe Joan Palevsky\nImprint in Classical Literature\nIn honor of beloved Virgil—"]
