from scriptor.page import Box, Line, PageModel, Span
from scriptor.reflow.textlines import reconstruct


def _frag(text, x0, baseline, *, x1=None, top=None):
    """A line fragment. ``top`` defaults just above the baseline."""
    x1 = x1 if x1 is not None else x0 + 6 * len(text)
    top = top if top is not None else baseline - 7.0
    box = Box(x0, top, x1, baseline + 2.0)
    return Line(spans=[Span(text, box=box, size=9.0)], box=box, baseline=baseline)


def test_fragments_on_one_baseline_become_one_printed_line():
    """Thil-Lorrain p.136: four fragments, one printed line, x order decides."""
    page = PageModel(
        index=1,
        width=312.0,
        lines=[
            _frag("I. Et", 40, 63.0),
            _frag("d'abord , comment supposer", 69, 63.0),
            _frag("qu'un", 200, 63.0),
            _frag("prélat", 230, 63.4),
            _frag("comme saint Lambert ait été assez", 30, 75.5),
        ],
    )

    result = reconstruct(page)

    assert result.measured is True
    assert result.lines == [
        "I. Et d'abord , comment supposer qu'un prélat",
        "comme saint Lambert ait été assez",
    ]


def test_clustering_uses_the_baseline_not_the_box_top():
    """Seeck p.120: within one printed line the box top scatters by 2.2pt.

    'falls' sits 2.2pt below 'sich' because it has no ascender. Clustering on the
    box would tear it out of its line and print it on its own.
    """
    page = PageModel(
        index=1,
        width=346.0,
        lines=[
            _frag("Herren,", 25.5, 98.34, top=91.08),
            _frag("falls", 84.9, 98.34, top=92.97),
            _frag("sie", 108.3, 98.34, top=92.84),
            _frag("sich dieses Verbrechens schuldig", 124.6, 98.34, top=90.77),
        ],
    )

    result = reconstruct(page)

    assert result.lines == ["Herren, falls sie sich dieses Verbrechens schuldig"]


def test_a_tolerance_is_needed_the_baselines_are_not_identical():
    """Seeck: 98.34 and 98.70 belong together; a bare equality check splits them."""
    page = PageModel(
        index=1, width=346.0,
        lines=[_frag("ihre", 25.5, 98.70), _frag("Herren,", 60.0, 98.34)],
    )

    assert reconstruct(page).lines == ["ihre Herren,"]
    assert len(reconstruct(page, tolerance=0.0).lines) == 2


def test_a_tolerance_of_two_would_merge_two_printed_lines():
    """Seeck's printed lines sit ~12.5pt apart, but footnote lines sit closer.

    Two points is too generous: it is why BASELINE_TOLERANCE is 1.0.
    """
    page = PageModel(
        index=1, width=346.0,
        lines=[_frag("erste Zeile", 25.5, 100.0), _frag("zweite Zeile", 25.5, 101.8)],
    )

    assert len(reconstruct(page).lines) == 2
    assert len(reconstruct(page, tolerance=2.0).lines) == 1


def test_already_whole_lines_are_left_alone():
    page = PageModel(
        index=1,
        width=331.0,
        lines=[_frag("documents of the same Viennois region", 30, 43.0),
               _frag("references to terrae of individual Jews", 30, 52.8)],
    )

    assert reconstruct(page).lines == [
        "documents of the same Viennois region",
        "references to terrae of individual Jews",
    ]


def test_a_wide_gap_inside_the_page_is_counted():
    page = PageModel(
        index=1,
        width=400.0,
        lines=[
            _frag("erste Zeile", 20, 50.0),
            _frag("left column", 20, 100.0, x1=150),
            _frag("right column", 320, 100.0, x1=380),
            _frag("letzte Zeile", 20, 150.0),
        ],
    )

    result = reconstruct(page)

    assert result.wide_gap_lines == 1


def test_a_running_head_and_its_page_number_do_not_warn():
    """Zuckerman p.212: 84pt of white between title and folio, at 332pt width.

    That is 25.3 % — a column break it is not. The topmost and bottommost printed
    lines are exempt, because that is where running heads and folios live.
    """
    page = PageModel(
        index=1,
        width=332.0,
        lines=[
            _frag("The First Generations of the Jewish Principate", 30, 25.0, x1=225),
            _frag("193", 309, 25.0, x1=325),
            _frag("body text of the page", 30, 60.0),
            _frag("folio", 30, 500.0, x1=60),
            _frag("299", 300, 500.0, x1=320),
        ],
    )

    result = reconstruct(page)

    assert result.lines[0] == "The First Generations of the Jewish Principate 193"
    assert result.wide_gap_lines == 0


def test_pages_without_geometry_are_passed_through_unchanged():
    page = PageModel(
        index=1,
        lines=[Line(spans=[Span("alpha")]), Line(spans=[]), Line(spans=[Span("beta")])],
    )

    result = reconstruct(page)

    assert result.measured is False
    assert result.lines == ["alpha", "", "beta"]
    assert result.wide_gap_lines == 0


def test_a_half_measured_page_is_not_reordered():
    """One line without a baseline and we measure nothing: sorting the rest would
    move the unmeasured line to an arbitrary place."""
    page = PageModel(
        index=1, width=300.0,
        lines=[_frag("gemessen", 20, 50.0), Line(spans=[Span("ungemessen")])],
    )

    result = reconstruct(page)

    assert result.measured is False
    assert result.lines == ["gemessen", "ungemessen"]


def test_an_empty_page_reconstructs_to_nothing():
    result = reconstruct(PageModel(index=1))
    assert result.lines == []
    assert result.measured is False


def _styled(parts, x0, baseline):
    """A printed line from (text, bold, italic) parts, laid out left to right."""
    spans, x = [], x0
    for text, bold, italic in parts:
        width = 6 * len(text)
        spans.append(Span(text, box=Box(x, baseline - 7.0, x + width, baseline + 2.0),
                          size=9.0, bold=bold, italic=italic))
        x += width
    box = Box(x0, baseline - 7.0, x, baseline + 2.0)
    return Line(spans=spans, box=box, baseline=baseline)


def test_the_emphasised_head_of_a_line_is_measured():
    """Sen et al. p.3 sets a run-in heading in italics and the prose that follows
    in roman, on one printed line: '3.2.1 Lexical Search (Grep). The grep tool …'
    """
    page = PageModel(
        index=1,
        width=612.0,
        lines=[
            _styled([("3.2.1 Lexical Search (Grep).", False, True),
                     (" The grep retrieval tool loads", False, False)], 55.0, 90.0),
            _styled([("2.3 Tool-Calling Architectures", True, False)], 55.0, 110.0),
            _styled([("Orthogonal to the choice of harness", False, False)], 55.0, 130.0),
        ],
    )

    result = reconstruct(page)

    assert result.emphases == [28, 30, 0]
    assert result.lines[0] == "3.2.1 Lexical Search (Grep). The grep retrieval tool loads"


def test_emphasis_across_two_fragments_counts_the_joining_space():
    """Sen et al. hands over the number and the title as separate fragments:
    '2.3' and 'Tool-Calling Architectures'. Assembly puts a space between them,
    and the emphasis run has to cover it, or the heading loses its last letter."""
    page = PageModel(
        index=1,
        width=612.0,
        lines=[
            _styled([("2.3", True, False)], 55.0, 90.0),
            _styled([("Tool-Calling Architectures", True, False)], 75.0, 90.0),
        ],
    )

    result = reconstruct(page)

    assert result.lines == ["2.3 Tool-Calling Architectures"]
    assert result.emphases == [len("2.3 Tool-Calling Architectures")]


def test_a_line_set_across_the_page_is_read_ahead_of_it():
    """arXiv stamps its preprints down the left margin: 'arXiv:2605.15184v1
    [cs.CL] 14 May 2026' in a box 27pt wide and 353pt tall.

    Its baseline puts it in the middle of the first paragraph, where it breaks a
    sentence in half. It is not deleted — it says where the paper came from — but
    it is read ahead of the page, not inside it. Ahead, because the foot of the
    page carries the printed page number, and that number is the citation.
    """
    page = PageModel(
        index=1,
        width=612.0,
        lines=[
            _frag("Modern LLM agents increasingly rely on RAG", 55.0, 300.0),
            Line(
                spans=[Span("arXiv:2605.15184v1 [cs.CL] 14 May 2026",
                            box=Box(10.9, 219.3, 37.6, 572.6), size=9.0)],
                box=Box(10.9, 219.3, 37.6, 572.6),
                baseline=250.0,
            ),
            _frag("to access external knowledge at inference time", 55.0, 312.0),
        ],
    )

    result = reconstruct(page)

    assert result.lines == [
        "arXiv:2605.15184v1 [cs.CL] 14 May 2026",
        "Modern LLM agents increasingly rely on RAG",
        "to access external knowledge at inference time",
    ]


def test_a_slightly_tall_scrap_is_not_a_margin_stamp():
    """Zuckerman p.399 carries an OCR scrap at the edge, '•־־׳־ 399', whose box is
    a little taller than wide. Treated as a stamp it survives into the text, where
    the page-label detection had been quietly dropping it.

    A stamp runs down the whole margin: it is *much* taller than it is wide.
    """
    box = Box(20.0, 700.0, 44.0, 730.0)          # 24pt wide, 30pt tall
    page = PageModel(
        index=1,
        width=332.0,
        lines=[
            _frag("prose line of the page", 30.0, 100.0),
            Line(spans=[Span("•־־׳־ 399", box=box, size=9.0)], box=box, baseline=725.0),
        ],
    )

    result = reconstruct(page)

    assert result.lines[-1] == "•־־׳־ 399"


# --- a folio in the margin beside the last line of text ---------------------
# Fried, *Karl der Große* (Beck 2013): the page number stands in the outer
# margin on the baseline of the last line of text, the running title below.

def _body(text, x0, baseline, x1=330.0, size=10.0):
    box = Box(x0, baseline - 8.0, x1, baseline + 2.0)
    return Line(spans=[Span(text, box=box, size=size)], box=box, baseline=baseline)


def _fried_page(folio_x0, folio, body_x0, title_x0):
    return PageModel(index=35, width=394.0, height=618.0, lines=[
        _body(folio, folio_x0, 537.8, x1=folio_x0 + 10, size=9.0),
        _body("Die unbekannte Kindheit eines Herrschers", title_x0, 566.0,
              x1=366.0, size=8.0),
        _body("haben. Doch besaß die Mutter, der vermutlich die Erziehung des ",
              body_x0, 468.5),
        _body("Kleinkindes, die Mutter, der Erziehung oblag, noch in ersten Jah-",
              body_x0, 482.4),
        _body("ren der Mutter, der vermutlich die Erziehung des Kindes oblag, ",
              body_x0, 496.2),
        _body("Kleinkindes oblag, noch in Karls ersten Königsjahren einigen Ein-",
              body_x0, 510.1),
        _body("ﬂuß auf den Sohn und unter den Franken, bevor Karl sich ihm ent-",
              body_x0, 523.9),
        _body("zog. Bertrada entstammte einer der mächtigsten Familien Austra-",
              body_x0, 537.8),
    ])


def test_a_folio_beside_the_last_line_on_a_recto_is_a_line_of_its_own():
    result = reconstruct(_fried_page(356.0, "35", 46.0, 221.0))
    assert result.lines[-3:] == [
        "zog. Bertrada entstammte einer der mächtigsten Familien Austra-",
        "Die unbekannte Kindheit eines Herrschers",
        "35",
    ]


def test_a_folio_beside_the_last_line_on_a_verso_is_a_line_of_its_own():
    # Read along, "Rom-" / "36 gründer" had become "Rom36 gründer".
    result = reconstruct(_fried_page(29.0, "36", 66.0, 29.0))
    assert result.lines[-3] == (
        "zog. Bertrada entstammte einer der mächtigsten Familien Austra-")
    assert result.lines[-1] == "36"


def test_a_running_footer_keeps_its_folio():
    # Wolf, Ando: the folio stands on the footer, which stands off the block.
    page = _fried_page(356.0, "35", 46.0, 221.0)
    title = page.lines[1]
    page.lines[1] = _body(title.text, 221.0, 537.8 + 30.0, x1=340.0, size=10.0)
    page.lines[0] = _body("35", 356.0, 537.8 + 30.0, x1=366.0, size=9.0)
    result = reconstruct(page)
    assert result.lines[-1] == "Die unbekannte Kindheit eines Herrschers 35"


def test_a_contents_page_keeps_its_numbers():
    # Every entry's number stands past the short titles; the last is no folio.
    entries = ["Vorwort", "Prolog", "Der Knabe", "Die Umwelt", "Der Kriegskönig"]
    lines = []
    for k, title in enumerate(entries):
        lines += [_body(title, 46.0, 100.0 + 14 * k, x1=46.0 + 8 * len(title)),
                  _body(str(9 + 20 * k), 356.0, 100.0 + 14 * k, x1=366.0, size=9.0)]
    result = reconstruct(PageModel(index=5, width=394.0, height=618.0, lines=lines))
    assert result.lines[-1] == "Der Kriegskönig 89"


def test_a_number_inside_the_type_area_stays_on_its_line():
    # A contents entry or a table's last cell ends at the measure, not past it.
    page = PageModel(index=5, width=394.0, height=618.0, lines=[
        _body("Vorwort", 46.0, 100.0, x1=90.0),
        _body("9", 320.0, 100.0, x1=330.0),
        _body("Der Knabe und seine Welt, ein langer Titel der Zeile", 46.0, 114.0),
    ])
    result = reconstruct(page)
    assert result.lines == ["Vorwort 9", "Der Knabe und seine Welt, ein langer Titel der Zeile"]


def test_a_marginal_number_beside_another_line_is_not_taken():
    # A paragraph number in the margin beside the first line counts the text.
    page = PageModel(index=5, width=394.0, height=618.0, lines=[
        _body("12", 340.0, 100.0, x1=350.0),
        _body("Erste Zeile des Absatzes mit seiner Randnummer daneben", 46.0, 100.0),
        _body("Zweite Zeile des Absatzes, die ohne jede Nummer auskommt", 46.0, 114.0),
    ])
    result = reconstruct(page)
    assert result.lines[0] == "Erste Zeile des Absatzes mit seiner Randnummer daneben 12"


# --- PageLines: the columns change together ---------------------------------

def _rec(n):
    from scriptor.reflow.textlines import Reconstruction
    return Reconstruction(
        lines=[f"line {k}" for k in range(n)], measured=True, wide_gap_lines=0,
        sizes=[10.0 + k for k in range(n)], indents=[50.0 + k for k in range(n)],
        emphases=[k for k in range(n)],
    )


def test_page_lines_of_an_uncut_page_keep_every_measurement():
    from scriptor.reflow.textlines import PageLines

    rec = _rec(3)
    page = PageLines.body(rec, None, rec.lines)
    assert page.sizes == [10.0, 11.0, 12.0]
    assert page.indents == [50.0, 51.0, 52.0]
    assert page.emphases == [0, 1, 2]


def test_a_label_tail_behind_a_note_cut_carries_no_measurement():
    # Two lines kept their source index, a peeled page label behind the cut
    # did not.
    from scriptor.reflow.footnotes import SmallTypeSplit
    from scriptor.reflow.textlines import PageLines

    rec = _rec(5)
    split = SmallTypeSplit(body=["line 0", "line 1", "17"], notes=["1 A note."], split_at=2)
    page = PageLines.body(rec, split, split.body)
    assert page.lines == ["line 0", "line 1", "17"]
    assert page.sizes == [10.0, 11.0, None]
    assert page.indents == [50.0, 51.0, None]
    assert page.emphases == [0, 1, 0]


def test_dropping_the_front_drops_it_from_every_column():
    from scriptor.reflow.textlines import PageLines

    rec = _rec(4)
    page = PageLines.body(rec, None, rec.lines).drop_front(2)
    assert page.lines == ["line 2", "line 3"]
    assert page.sizes == [12.0, 13.0]
    assert page.indents == [52.0, 53.0]
    assert page.emphases == [2, 3]


def test_replaced_lines_carry_their_own_sizes_and_no_emphasis():
    from scriptor.reflow.textlines import PageLines

    rec = _rec(2)
    page = PageLines.body(rec, None, rec.lines).replaced(["a", "b", "c"], [9.0, None, 9.0],
                                                        [40.0, None, None])
    assert page.lines == ["a", "b", "c"]
    assert page.sizes == [9.0, None, 9.0]
    assert page.indents == [40.0, None, None]
    assert page.emphases == [0, 0, 0]


def _sized(text, x0, baseline, size, *, x1=None):
    x1 = x1 if x1 is not None else x0 + 0.5 * size * len(text)
    box = Box(x0, baseline - 0.75 * size, x1, baseline + 0.25 * size)
    return Line(spans=[Span(text, box=box, size=size)], box=box, baseline=baseline)


def test_a_note_number_raised_before_its_note_stays_on_the_note_line():
    """MDPI: the number in 6pt, three points above the 8pt note's baseline.

    Clustered on the baseline it was a line of its own, and the note lost the
    number that opens it.
    """
    page = PageModel(index=3, width=595.0, lines=[
        _sized("2", 76.5, 721.3, 6.0, x1=79.5),
        _sized("Biblical quotations herein follow the NKJV.", 90.7, 724.2, 8.0),
        _sized("3", 76.5, 731.2, 6.0, x1=79.5),
        _sized("Ancient Near Eastern influence upon Greek culture", 90.7, 734.1, 8.0),
    ])
    assert reconstruct(page).lines == [
        "2 Biblical quotations herein follow the NKJV.",
        "3 Ancient Near Eastern influence upon Greek culture",
    ]


def test_a_raised_number_behind_the_line_end_joins_it_at_the_right():
    page = PageModel(index=1, width=595.0, lines=[
        _sized("Following the division, Homullus took over", 72.0, 473.7, 10.0, x1=400.0),
        _sized("2", 401.0, 468.5, 7.0, x1=404.5),
    ])
    assert reconstruct(page).lines == ["Following the division, Homullus took over 2"]


def test_a_number_of_body_size_or_far_above_stays_a_line_of_its_own():
    """A folio over the text, a list number set in the text's own size."""
    page = PageModel(index=1, width=595.0, lines=[
        _sized("18", 72.0, 40.0, 8.0, x1=82.0),            # far above: a folio
        _sized("First line of the text on the page", 72.0, 60.0, 10.0),
        # Same size, between two lines: not raised. (Two points off a line it
        # would be that line's own scatter, see the tests below.)
        _sized("4", 60.0, 67.0, 10.0, x1=65.0),
        _sized("Another line of the text", 72.0, 74.0, 10.0),
    ])
    assert reconstruct(page).lines[0] == "18"
    assert "4" in reconstruct(page).lines


def test_words_scattered_on_the_baseline_stay_one_line():
    """The OCR layer of a scan: each word on a baseline of its own.

    Costa-Lima p. 468: three fragments of one printed line, 1.3pt apart, came
    out as two lines, and the sentence read "galloping horses, is how one's
    ideas have been moans, mess, and death? What matters fertilized."
    """
    page = PageModel(index=2, width=426.6, lines=[
        _sized("What had he seen, however, except confusion, galloping horses,",
               58.4, 89.52, 11.0, x1=378.9),
        _sized("is how one's ideas have been", 240.1, 101.28, 11.0, x1=376.2),
        _sized("moans, mess, and death? What matters", 58.6, 102.60, 11.0, x1=249.4),
        _sized("fertilized.", 58.6, 113.40, 11.0, x1=116.4),
    ])
    rec = reconstruct(page)
    assert rec.lines == [
        "What had he seen, however, except confusion, galloping horses,",
        "moans, mess, and death? What matters is how one's ideas have been",
        "fertilized.",
    ]
    assert rec.rejoined == 1


def test_a_lone_fragment_joins_a_line_of_several():
    """Costa-Lima p. 468: "and was" stood 2.5pt above the rest of its line."""
    page = PageModel(index=2, width=426.6, lines=[
        _sized("and was", 332.3, 506.16, 11.0, x1=376.6),
        _sized("ognized, Vico simultaneously", 58.6, 508.68, 11.0, x1=210.5),
        _sized("explored several arguments,", 197.6, 508.68, 11.0, x1=342.4),
    ])
    assert reconstruct(page).lines == [
        "ognized, Vico simultaneously explored several arguments, and was",
    ]


def test_a_marginal_note_beside_a_scattered_line_stays_apart():
    """Close on the baseline but standing off from the text: not the line."""
    page = PageModel(index=1, width=500.0, lines=[
        _sized("Randnote", 10.0, 100.0, 10.0, x1=50.0),
        _sized("the text of the line itself", 80.0, 102.0, 10.0, x1=300.0),
    ])
    assert reconstruct(page).lines == ["Randnote", "the text of the line itself"]


def test_a_caption_in_a_smaller_size_beside_the_text_stays_apart():
    """Fried, Karl der Große: legends in 8.5pt beside text in 10pt, the two
    baselines 2.85pt apart. The page sets its sizes exactly."""
    page = PageModel(index=55, width=500.0, lines=[
        _sized("aus dem Kloster Wes-", 20.0, 100.0, 8.5, x1=110.0),
        _sized("den ungerechten König geißelten. In Karls", 118.0, 102.85, 10.0, x1=400.0),
    ])
    assert len(reconstruct(page).lines) == 2


def test_where_the_sizes_are_noise_they_do_not_split_a_line():
    """Partner, Murdered Magicians: the OCR layer gives each word a size of
    its own (7.1 to 10.3pt in one line), and a quotation in single quotes
    stood on a baseline of its own -- read ahead of the words before it."""
    words = [("The", 19.0, 37.5, 10.3, 300.81), ("ambiguity", 44.7, 91.5, 8.67, 300.81),
             ("of our approach", 98.5, 179.1, 8.89, 300.95), ("to", 186.2, 194.7, 7.06, 300.95),
             ("chivalry and", 201.7, 262.5, 7.66, 298.81), ("to", 269.6, 278.1, 7.06, 300.81),
             ("the", 285.0, 299.0, 7.74, 300.67)]
    # The rest of the page, each word in a size of its own, as such a layer has it.
    rest = [_sized(f"word{k}", 19.0 + 40 * (k % 7), 313.0 + 12.2 * (k // 7),
                   7.0 + 0.13 * k, x1=19.0 + 40 * (k % 7) + 34)
            for k in range(28)]
    page = PageModel(index=13, width=320.0, lines=[
        _sized(t, x0, bl, size, x1=x1) for t, x0, x1, size, bl in words
    ] + rest)
    assert reconstruct(page).lines[0] == (
        "The ambiguity of our approach to chivalry and to the"
    )


def test_two_layers_of_the_same_line_are_not_joined():
    """Overlapping by the measure: a second text layer, not a fragment."""
    page = PageModel(index=1, width=500.0, lines=[
        _sized("the text of the line", 80.0, 100.0, 10.0, x1=300.0),
        _sized("the text of the line", 82.0, 102.0, 10.0, x1=302.0),
    ])
    assert len(reconstruct(page).lines) == 2
