"""The note order: every footnote number read against the volume's count
(reflow/noteorder.py)."""
from scriptor.reflow import noteorder as no
from scriptor.reflow.core import Page


def _pages(*numbers, body=None):
    """One page per list of note numbers, each with its markers in the text."""
    out = []
    for i, nums in enumerate(numbers):
        text = body[i] if body else " ".join(f"Wort [{n}] weiter" for n in nums)
        out.append(Page(i + 1, [text], {n: f"note {n}" for n in nums}, label=str(i + 1),
                        index=i + 1))
    return out


def _counted(pages):
    order = no.read_order(pages)
    no.apply(pages, order)
    return [list(p.footnotes) for p in pages], order


def test_a_digit_misread_is_read_against_the_count():
    numbers, order = _counted(_pages([69, 70, 71, 12, 73, 74], [75, 76]))
    assert numbers == [[69, 70, 71, 72, 73, 74], [75, 76]]
    assert order.changes == {0: {12: 72}}


def test_a_page_misread_throughout_is_read_back_into_the_count():
    """A font whose 3 was taken for an 8: 300 to 305 read as 800 to 805, and
    303 -- two 3s -- as "808", which only the volume's habit reads back."""
    numbers, order = _counted(_pages([297, 298, 299, 800], [801, 802, 808, 804, 805],
                                     [306, 307, 308, 309]))
    assert numbers[0] == [297, 298, 299, 300]
    assert numbers[1] == [301, 302, 303, 304, 305]
    assert order.habits[("8", "3")] >= 7


def test_the_volumes_habit_decides_between_two_readings():
    """"18" after 12 could be 13 or 16; the volume takes 8 for 3 again and
    again, so it is 13 -- the 14 to 16 the next page needs confirm it."""
    pages = _pages([10, 11, 12, 18], [14, 15, 16, 17], [88, 19, 20, 21],
                   [22, 28, 24, 25], [26, 27, 28, 29], [80, 31, 82], [33, 34])
    numbers, order = _counted(pages)
    assert numbers[0] == [10, 11, 12, 13]
    assert numbers[2] == [18, 19, 20, 21] or numbers[2][0] == 18
    assert numbers[5] == [30, 31, 32]
    assert order.habits[("8", "3")] >= 3


def test_a_note_the_count_passes_over_is_no_reason_to_change_anything():
    numbers, order = _counted(_pages([96, 97, 99, 100], [101, 103]))
    assert numbers == [[96, 97, 99, 100], [101, 103]]
    assert not order.changes


def test_a_count_that_starts_again_is_a_run_not_a_misreading():
    numbers, order = _counted(_pages([118, 119, 120, 121], [1, 2, 4, 5], [6, 7, 8]))
    assert numbers == [[118, 119, 120, 121], [1, 2, 4, 5], [6, 7, 8]]
    assert order.restarts == [1] and not order.changes


def test_notes_numbered_on_each_page_are_left_alone():
    pages = _pages([1, 2, 3], [1, 2], [1, 2, 3, 4], [1], [1, 2])
    numbers, order = _counted(pages)
    assert numbers == [[1, 2, 3], [1, 2], [1, 2, 3, 4], [1], [1, 2]]
    assert not order.changes
    assert "anew on every page" in no.describe(pages, order)[0]


def test_a_stray_that_fits_no_count_is_left_as_read():
    numbers, order = _counted(_pages([4, 5, 7, 1], [10, 11]))
    assert numbers == [[4, 5, 7, 1], [10, 11]]
    assert order.dropped == [(0, 1)]


def test_markers_are_read_against_the_notes_not_renamed_with_them():
    """The "78" under the text is note 73, the "78" in it note 76."""
    pages = _pages([69, 70, 71, 72], [78, 74, 75, 76], [77],
                   body=["a [69] b [70] c [71] d [72]",
                         "erst [74] dann [75] und [78] Ende",
                         "e [77]"])
    numbers, _ = _counted(pages)
    assert numbers[1] == [73, 74, 75, 76]
    assert pages[1].body_lines == ["erst [74] dann [75] und [76] Ende"]


def test_a_marker_left_in_the_text_is_found_under_the_right_number():
    """The definition read "83" kept its marker from being found: "Wort33"."""
    pages = _pages([30, 31, 32], [83, 34], [35],
                   body=["a [30] b [31] c [32]", "das Wort.33 und [34] hier", "x [35]"])
    numbers, _ = _counted(pages)
    assert numbers[1] == [33, 34]
    assert "[33]" in pages[1].body_lines[0]


def test_notes_listed_out_of_order_are_not_swapped():
    """Two columns of notes, or a continuation set in between: "23" before
    "22". Both are read right; neither becomes the other."""
    numbers, order = _counted(_pages([18, 19, 20, 21], [23, 22, 24], [25, 26]))
    assert numbers[1] == [23, 22, 24]
    assert not order.changes


def test_an_index_citing_notes_is_not_counted():
    pages = _pages([1, 2, 3], [4, 5], [28, 12, 7])
    pages[2].mode = "entries-index"
    order = no.read_order(pages)
    assert order.reads == 5 and not order.changes


def test_a_count_that_jumps_and_goes_on_is_kept():
    """An essay that continues an older numbering: 124, then 225 onwards."""
    pages = _pages([120, 121, 122, 123, 124], [225, 226, 227], [228, 229, 230, 231],
                   [232, 233, 234], [235, 236])
    numbers, order = _counted(pages)
    assert numbers[1] == [225, 226, 227] and not order.changes


def test_numbers_that_are_mostly_noise_are_not_read_against_a_count():
    pages = _pages([2], [1], [12], [12], [17], [33, 27], [19], [122], [21], [6], [83], [14])
    numbers, order = _counted(pages)
    assert not order.changes
    assert any("irregular" in line for line in no.describe(pages, order))


def test_a_sparse_list_read_as_notes_is_left_as_read():
    """A list of the author's writings, numbered through, of which a few
    entries were read as notes: one change must not pull the next."""
    pages = _pages([2, 3, 4, 5], [6, 7], [8, 9], [47, 59, 64, 74, 77, 90, 97])
    numbers, order = _counted(pages)
    assert numbers[3] == [47, 59, 64, 74, 77, 90, 97]


def test_a_number_held_by_the_count_on_one_side_only_stays():
    """The last note of a run has no number after it to confirm a change."""
    numbers, order = _counted(_pages([20, 21, 22, 23], [24, 25, 26, 97], [1, 2, 3]))
    assert numbers[1] == [24, 25, 26, 97] and not order.changes
