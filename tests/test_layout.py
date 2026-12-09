"""Page layout: grid size, positions and pagination (rules 8 and 28)."""

import math

import pytest

from app.services.layout import (
    A4_HEIGHT_MM,
    A4_WIDTH_MM,
    Grid,
    LayoutError,
    PageSpec,
    compute_grid,
    paginate,
    to_mm,
)


def grid(w: float, h: float, **spec: float) -> Grid:
    return compute_grid(w, h, PageSpec(**spec))


def test_defaults_are_a4_with_10mm_margin_and_no_gaps():
    spec = PageSpec()
    assert (spec.width_mm, spec.height_mm) == (210, 297)
    assert (spec.margin_mm, spec.gap_x_mm, spec.gap_y_mm) == (10, 0, 0)
    assert (spec.printable_width_mm, spec.printable_height_mm) == (190, 277)


def test_units_convert_to_millimetres():
    assert to_mm(5, "cm") == 50
    assert to_mm(8.4, "cm") == pytest.approx(84)
    assert to_mm(50, "mm") == 50


# --- grid size ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "size, expected",
    [
        ((50, 30), (3, 9)),        # minimal test template
        ((25.4, 27.9), (7, 9)),    # sample 19 (approx.)
        ((84, 67), (2, 4)),        # sample 21 (approx.)
        ((59.2, 84.6), (3, 3)),    # sample 23 (approx.)
    ],
)
def test_grid_with_default_spacing(size, expected):
    g = grid(*size)
    assert (g.columns, g.rows) == expected


def test_exact_fit_is_not_lost_to_rounding():
    # 190 / 95 = 2 exactly; 277 / 27.7 = 10 exactly (27.7 is not exact in binary).
    g = grid(95, 27.7)
    assert (g.columns, g.rows) == (2, 10)


def test_gaps_reduce_tags_per_row_independently():
    # 3·60 + 2·5 = 190 fits exactly; a 6 mm gap pushes the third tag out.
    assert grid(60, 30, gap_x_mm=5).columns == 3
    assert grid(60, 30, gap_x_mm=6).columns == 2
    # Horizontal gaps do not affect rows, and vice versa.
    assert grid(60, 30, gap_x_mm=6).rows == 9
    assert grid(60, 30, gap_y_mm=10).columns == 3


def test_vertical_gap_count():
    # n·30 + (n−1)·10 ≤ 277  ->  n ≤ 7.175  ->  7 rows
    assert grid(60, 30, gap_y_mm=10).rows == 7


def test_gap_is_only_between_tags_not_after_the_last():
    # Two 90 mm tags with a 10 mm gap use exactly 190 mm.
    assert grid(90, 30, gap_x_mm=10).columns == 2


def test_zero_margin_uses_the_whole_page():
    g = grid(70, 99, margin_mm=0)
    assert (g.columns, g.rows) == (3, 3)


# --- layout errors ------------------------------------------------------------------------


def test_tag_filling_the_printable_area_exactly_fits():
    g = grid(190, 277)
    assert (g.columns, g.rows) == (1, 1)


@pytest.mark.parametrize("size", [(190.01, 30), (50, 277.01), (300, 400)])
def test_tag_larger_than_printable_area_is_a_layout_error(size):
    with pytest.raises(LayoutError, match="does not fit within the printable area of 190 × 277 mm"):
        grid(*size)


def test_large_margin_can_make_any_tag_unfit():
    with pytest.raises(LayoutError):
        grid(50, 30, margin_mm=100)  # 210 − 200 = 10 mm wide printable area


def test_margins_larger_than_the_page_are_reported_without_negative_sizes():
    with pytest.raises(LayoutError, match="printable area of 0 × 0 mm"):
        grid(10, 10, margin_mm=200)


@pytest.mark.parametrize("field", ["margin_mm", "gap_x_mm", "gap_y_mm"])
@pytest.mark.parametrize("value", [-0.1, math.inf, math.nan])
def test_spacing_must_be_non_negative_and_finite(field, value):
    with pytest.raises(ValueError, match=field):
        PageSpec(**{field: value})


# --- positions ----------------------------------------------------------------------------


def test_positions_go_left_to_right_then_next_row():
    g = grid(50, 30)  # 3 columns
    assert g.position(0) == (10, 10)
    assert g.position(1) == (60, 10)
    assert g.position(2) == (110, 10)
    assert g.position(3) == (10, 40)


def test_positions_include_gaps():
    g = grid(50, 30, gap_x_mm=4, gap_y_mm=6)
    assert g.position(1) == (64, 10)
    assert g.position(g.columns) == (10, 46)


def test_every_slot_lies_inside_the_margins():
    spec = PageSpec(margin_mm=7, gap_x_mm=3, gap_y_mm=2)
    g = compute_grid(41, 23, spec)
    for i in range(g.tags_per_page):
        x, y = g.position(i)
        assert x >= spec.margin_mm and y >= spec.margin_mm
        assert x + 41 <= A4_WIDTH_MM - spec.margin_mm + 1e-9
        assert y + 23 <= A4_HEIGHT_MM - spec.margin_mm + 1e-9


# --- pagination ---------------------------------------------------------------------------


def test_no_items_means_no_pages():
    assert paginate([], grid(50, 30)) == []


def test_items_fill_pages_in_order_and_overflow_to_the_next():
    g = grid(50, 30)  # 27 per page
    items = list(range(60))
    pages = paginate(items, g)
    assert [len(p.slots) for p in pages] == [27, 27, 6]
    assert [s.item for p in pages for s in p.slots] == items
    # Each new page starts again at the top-left slot.
    assert (pages[1].slots[0].x_mm, pages[1].slots[0].y_mm) == (10, 10)


def test_exactly_one_full_page():
    g = grid(50, 30)
    pages = paginate(list(range(27)), g)
    assert len(pages) == 1 and len(pages[0].slots) == 27


def test_requested_copies_keep_their_order():
    # 2× Samsung + 1× iPhone -> three tags in that order (rule 9).
    pages = paginate(["samsung", "samsung", "iphone"], grid(84, 67))
    assert [s.item for s in pages[0].slots] == ["samsung", "samsung", "iphone"]
    assert [(s.x_mm, s.y_mm) for s in pages[0].slots] == [(10, 10), (94, 10), (10, 77)]


def test_one_tag_per_page():
    pages = paginate(["a", "b"], grid(190, 277))
    assert [[s.item for s in p.slots] for p in pages] == [["a"], ["b"]]
