"""Text fitting and the bundled font (rules 10 and 15)."""

import pytest

from app.formatting import NBSP
from app.services.render.fonts import missing_characters, string_width_pt
from app.services.render.text import candidate_sizes, fit_text, wrap_words

# Text from the three reference designs.
SAMPLE_TEXTS = [
    "Басқа желілерге", "На другие сети", "трафик", "Интернет", "Тарифпен", "С тарифом",
    "Тарифсіз", "Без тарифа", "Барлық бөліп төлеу нұсқалары", "Все варианты рассрочки",
    "ай", "мес", "мин", "ГБ", "В КОМПЛЕКТЕ ДЕШЕВЛЕ", "смартфон", "тариф", "KCELL", "Trade-In",
    "414 996 ₸", "69 166 x 6",
]
KAZAKH_LETTERS = "ӘәҒғҚқҢңӨөҰұҮүҺһІі"


@pytest.mark.parametrize("bold", [False, True])
def test_font_covers_sample_text_kazakh_letters_and_tenge(bold):
    for text in [*SAMPLE_TEXTS, KAZAKH_LETTERS, "₸", NBSP]:
        assert missing_characters(text, bold) == [], text


def test_missing_characters_are_detected():
    assert missing_characters("ok 😀", bold=False) == ["😀"]


def test_candidate_sizes_step_down_to_the_minimum():
    assert candidate_sizes(8, 7) == [8, 7.75, 7.5, 7.25, 7]
    assert candidate_sizes(8, None) == [8]
    assert candidate_sizes(8, 7.9) == [8, 7.9]


def test_wrap_breaks_on_spaces_and_keeps_explicit_breaks():
    width = string_width_pt("Apple AirPods 5", False, 8) + 0.1
    assert wrap_words("Apple AirPods 5 with Wireless", False, 8, width) == ["Apple AirPods 5", "with Wireless"]
    assert wrap_words("ай\nмес", False, 6, 100) == ["ай", "мес"]


def test_wrap_never_breaks_at_a_no_break_space():
    price = f"414{NBSP}996"
    narrow = string_width_pt("414", True, 12) + 1  # wide enough for "414", not for the whole price
    assert wrap_words(price, True, 12, narrow) is None


def test_wrap_fails_when_a_single_word_is_too_wide():
    assert wrap_words("Supercalifragilistic", False, 10, 20) is None


def fit(text, **overrides):
    options = dict(
        bold=False, font_size_pt=10, min_font_size_pt=None, overflow="single_line",
        max_lines=None, line_height=1.2, max_width_pt=100, max_height_pt=100,
    )
    options.update(overrides)
    return fit_text(text, **options)


def test_text_that_fits_keeps_its_size():
    fitted = fit("Short")
    assert fitted.font_size_pt == 10
    assert fitted.lines == ("Short",)


def test_single_line_shrinks_to_fit_width():
    width = string_width_pt("A fairly long product name", False, 10)
    fitted = fit("A fairly long product name", max_width_pt=width * 0.9, min_font_size_pt=8)
    assert 8 <= fitted.font_size_pt < 10
    assert fitted.width_pt <= width * 0.9 + 1e-6


def test_single_line_that_cannot_fit_at_minimum_returns_none():
    assert fit("A fairly long product name", max_width_pt=20, min_font_size_pt=8) is None


def test_wrap_prefers_more_lines_over_a_smaller_font():
    text = "Apple AirPods 5 with Wireless Charging Case White"
    one_line = string_width_pt(text, True, 8)
    fitted = fit(text, bold=True, font_size_pt=8, min_font_size_pt=6, overflow="wrap",
                 max_lines=2, max_width_pt=one_line * 0.6, max_height_pt=40)
    assert fitted.font_size_pt == 8
    assert len(fitted.lines) == 2


def test_wrap_shrinks_when_max_lines_is_reached():
    text = "Apple AirPods 5 with Wireless Charging Case White"
    one_line = string_width_pt(text, True, 8)
    fitted = fit(text, bold=True, font_size_pt=8, min_font_size_pt=5, overflow="wrap",
                 max_lines=2, max_width_pt=one_line * 0.45, max_height_pt=40)
    assert fitted is not None
    assert fitted.font_size_pt < 8
    assert len(fitted.lines) == 2


def test_wrap_respects_box_height():
    # Two lines of 10 pt with line height 1.2 need 24 pt.
    assert fit("one two", overflow="wrap", max_width_pt=25, max_height_pt=23) is None
    assert fit("one two", overflow="wrap", max_width_pt=25, max_height_pt=24) is not None


def test_single_line_without_width_limit_is_measured_only():
    fitted = fit("x" * 200, max_width_pt=None)
    assert fitted.font_size_pt == 10
    assert fitted.width_pt > 100
