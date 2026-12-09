"""Composition: product values, stack alignment and per-product issues (rules 4, 15, 16, 17, 27)."""

from pathlib import Path

import pytest

from app.formatting import NBSP
from app.models.product import Product
from app.services.render.compose import ImageOp, QrOp, RectOp, TextRun, compose_tag, pt_to_mm
from app.services.render.fonts import string_width_pt
from app.services.template_validation import validate_template


def product(**fields) -> Product:
    return Product.model_validate({"id": "p", **fields})


SAMSUNG = product(
    name="Samsung Galaxy S25 FE 5G White, 128 GB",
    price_with_tariff=414996,
    installment={"monthly_payment": 69166, "months": 6},
    qr_data="https://activ.kz/shop/shorturl/yvFZiX/",
)


def compose(template_data, item, assets_dir):
    template = validate_template(template_data, assets_dir=assets_dir)
    return compose_tag(template, item, assets_dir)


def texts(ops) -> list[str]:
    return [op.text for op in ops if isinstance(op, TextRun)]


def test_minimal_template_composes(template_data, assets_dir):
    tag = compose(template_data, SAMSUNG, assets_dir)
    assert tag.issues == []
    assert texts(tag.ops) == ["Samsung Galaxy S25 FE 5G", "White, 128 GB", f"414{NBSP}996", "₸"]
    (qr,) = [op for op in tag.ops if isinstance(op, QrOp)]
    assert qr.data == SAMSUNG.qr_data
    assert (qr.x_mm, qr.y_mm, qr.size_mm) == (34, 12, 16)


def test_fixed_text_and_formatted_fields_are_joined(template_data, assets_dir):
    template_data["elements"] = [{
        "type": "text", "x": 0, "y": 0, "width": 50, "height": 10, "font_size_pt": 8,
        "content": [{"field": "installment.monthly_payment", "format": "thousands"}, " ₸/month × ",
                    {"field": "installment.months"}],
    }]
    assert texts(compose(template_data, SAMSUNG, assets_dir).ops) == [f"69{NBSP}166 ₸/month × 6"]


def test_centimetres_are_converted(template_data, assets_dir):
    template_data.update(unit="cm", size={"width": 5, "height": 3})
    template_data["elements"] = [
        {"type": "rect", "x": 0.5, "y": 1, "width": 2, "height": 1.5, "fill": "#000000", "corner_radius": 0.2},
        {"type": "qr", "x": 3.4, "y": 1.2, "size": 1.6},
    ]
    rect, qr = compose(template_data, SAMSUNG, assets_dir).ops
    assert isinstance(rect, RectOp)
    assert (rect.x_mm, rect.y_mm, rect.width_mm, rect.height_mm, rect.corner_radius_mm) == (5, 10, 20, 15, 2)
    assert (qr.x_mm, qr.y_mm, qr.size_mm) == pytest.approx((34, 12, 16))


# --- text placement -----------------------------------------------------------------------


def one_text(**overrides):
    element = {"type": "text", "x": 10, "y": 5, "width": 30, "height": 10, "font_size_pt": 10, "content": "Hi"}
    element.update(overrides)
    return element


@pytest.mark.parametrize("align, expected", [("left", 0.0), ("center", 0.5), ("right", 1.0)])
def test_horizontal_alignment(template_data, assets_dir, align, expected):
    template_data["elements"] = [one_text(align=align)]
    (run,) = compose(template_data, SAMSUNG, assets_dir).ops
    free = 30 - pt_to_mm(string_width_pt("Hi", False, 10))
    assert run.x_mm == pytest.approx(10 + free * expected)


def test_vertical_alignment_moves_the_baseline(template_data, assets_dir):
    baselines = {}
    for valign in ("top", "center", "bottom"):
        template_data["elements"] = [one_text(valign=valign)]
        (run,) = compose(template_data, SAMSUNG, assets_dir).ops
        baselines[valign] = run.baseline_mm
    assert baselines["top"] < baselines["center"] < baselines["bottom"]
    assert baselines["center"] - baselines["top"] == pytest.approx(baselines["bottom"] - baselines["center"])


def test_long_name_wraps_then_shrinks(template_data, assets_dir):
    long_name = product(name="Apple AirPods 5 with Wireless Charging Case White, Extra Long Edition")
    template_data["elements"] = [one_text(
        x=0, width=50, height=8, overflow="wrap", max_lines=2, font_size_pt=9, min_font_size_pt=6, bold=True,
        content=[{"field": "name"}])]
    runs = compose(template_data, long_name, assets_dir).ops
    assert len(runs) == 2
    assert runs[0].font_size_pt < 9
    assert " ".join(r.text for r in runs) == long_name.name


def test_text_that_cannot_fit_is_an_issue_not_truncated(template_data, assets_dir):
    template_data["elements"] = [one_text(width=10, font_size_pt=12, min_font_size_pt=10,
                                          content=[{"field": "price_with_tariff", "format": "thousands"}, " ₸"])]
    tag = compose(template_data, product(price_with_tariff=414996), assets_dir)
    assert tag.ops == []
    (issue,) = tag.issues
    assert issue.element == "elements[0]"
    assert "does not fit on one line" in issue.reason and "even at 10 pt" in issue.reason


# --- stack (rule 16) ----------------------------------------------------------------------


def price_stack(align: str) -> dict:
    return {
        "type": "stack", "x": 5, "y": 5, "width": 40, "height": 10, "align": align, "gap": 1,
        "children": [
            {"type": "text", "font_size_pt": 14, "bold": True,
             "content": [{"field": "price_with_tariff", "format": "thousands"}]},
            {"type": "text", "font_size_pt": 14, "content": "₸"},
        ],
    }


def stack_runs(template_data, price, assets_dir, align="left"):
    template_data["elements"] = [price_stack(align)]
    tag = compose(template_data, product(price_with_tariff=price), assets_dir)
    assert tag.issues == []
    return tag.ops


@pytest.mark.parametrize("price", [9990, 414990])
def test_currency_moves_with_the_price_and_keeps_its_gap(template_data, assets_dir, price):
    amount, currency = stack_runs(template_data, price, assets_dir)
    amount_width = pt_to_mm(string_width_pt(amount.text, True, 14))
    assert currency.x_mm == pytest.approx(amount.x_mm + amount_width + 1)


@pytest.mark.parametrize("price", [9990, 414990])
def test_centred_stack_keeps_the_whole_group_centred(template_data, assets_dir, price):
    amount, currency = stack_runs(template_data, price, assets_dir, align="center")
    right_edge = currency.x_mm + pt_to_mm(string_width_pt("₸", False, 14))
    left_space = amount.x_mm - 5
    right_space = 45 - right_edge
    assert left_space == pytest.approx(right_space)


def test_right_aligned_stack_ends_at_the_stack_edge(template_data, assets_dir):
    _, currency = stack_runs(template_data, 414990, assets_dir, align="right")
    assert currency.x_mm + pt_to_mm(string_width_pt("₸", False, 14)) == pytest.approx(45)


def test_two_line_unit_label_next_to_the_payment(template_data, assets_dir):
    # Sample 21: "69 166 x 6" on one line, "ай/мес" on two lines beside it.
    template_data["elements"] = [{
        "type": "stack", "x": 2, "y": 4, "width": 46, "height": 9, "align": "center", "gap": 0.8,
        "children": [
            {"type": "text", "font_size_pt": 18, "bold": True, "color": "#FFFFFF",
             "content": [{"field": "installment.monthly_payment", "format": "thousands"}, " x ",
                         {"field": "installment.months"}]},
            {"type": "text", "overflow": "wrap", "max_lines": 2, "width": 5, "font_size_pt": 6,
             "bold": True, "color": "#FFFFFF", "line_height": 1.0, "content": "ай\nмес"},
        ],
    }]
    tag = compose(template_data, SAMSUNG, assets_dir)
    assert tag.issues == []
    payment, ai, mes = tag.ops
    assert payment.text == f"69{NBSP}166 x 6"
    assert (ai.text, mes.text) == ("ай", "мес")
    assert ai.x_mm == mes.x_mm > payment.x_mm
    assert ai.baseline_mm < mes.baseline_mm


def test_stack_shrinks_single_lines_to_fit(template_data, assets_dir):
    template_data["elements"] = [price_stack("left")]
    template_data["elements"][0]["width"] = 18
    for child in template_data["elements"][0]["children"]:
        child["min_font_size_pt"] = 8
    tag = compose(template_data, product(price_with_tariff=414990), assets_dir)
    assert tag.issues == []
    assert all(run.font_size_pt < 14 for run in tag.ops)


def test_stack_too_narrow_even_at_minimum_is_an_issue(template_data, assets_dir):
    template_data["elements"] = [price_stack("left")]
    template_data["elements"][0]["width"] = 10
    tag = compose(template_data, product(price_with_tariff=414990), assets_dir)
    (issue,) = tag.issues
    assert issue.element == "elements[0]"
    assert "even at minimum font sizes" in issue.reason


def test_stack_with_icon(template_data, assets_dir):
    template_data["elements"] = [{
        "type": "stack", "x": 0, "y": 0, "width": 40, "height": 6, "gap": 1,
        "children": [
            {"type": "image", "src": "icons/phone.svg", "width": 4, "height": 4},
            {"type": "text", "font_size_pt": 10, "content": [{"field": "tariff.minutes_to_other_networks"}, "мин"]},
        ],
    }]
    icon, run = compose(template_data, product(tariff={"minutes_to_other_networks": 120}), assets_dir).ops
    assert isinstance(icon, ImageOp)
    assert (icon.x_mm, icon.y_mm) == (0, 1)  # vertically centred in the 6 mm stack
    assert run.x_mm == pytest.approx(5)
    assert run.text == "120мин"


# --- issues (rule 27) ---------------------------------------------------------------------


def test_missing_values_are_reported_per_field(template_data, assets_dir):
    tag = compose(template_data, product(), assets_dir)
    assert {(i.element, i.field, i.reason) for i in tag.issues} == {
        ("elements[0]", "name", "missing value"),
        ("elements[1].children[0]", "price_with_tariff", "missing value"),
        ("elements[2]", "qr_data", "missing value"),
    }


def test_blank_qr_data_counts_as_missing(template_data, assets_dir):
    tag = compose(template_data, SAMSUNG.model_copy(update={"qr_data": "  "}), assets_dir)
    assert [(i.element, i.field) for i in tag.issues] == [("elements[2]", "qr_data")]


def test_template_without_qr_ignores_missing_qr_data(template_data, assets_dir):
    del template_data["elements"][2]
    tag = compose(template_data, SAMSUNG.model_copy(update={"qr_data": None}), assets_dir)
    assert tag.issues == []


def test_line_break_in_a_single_line_value_is_an_issue(template_data, assets_dir):
    template_data["elements"] = [one_text(content=[{"field": "name"}])]
    tag = compose(template_data, product(name="Line one\nLine two"), assets_dir)
    assert tag.issues[0].field == "name"
    assert "line break" in tag.issues[0].reason


def test_characters_missing_from_the_font_are_an_issue(template_data, assets_dir):
    template_data["elements"] = [one_text(content=[{"field": "name"}])]
    tag = compose(template_data, product(name="Phone 😀"), assets_dir)
    assert "not in the bundled font: 😀" in tag.issues[0].reason


def test_qr_data_too_long_is_an_issue(template_data, assets_dir):
    tag = compose(template_data, SAMSUNG.model_copy(update={"qr_data": "x" * 5000}), assets_dir)
    assert [(i.element, i.field) for i in tag.issues] == [("elements[2]", "qr_data")]
    assert "too long" in tag.issues[0].reason


def test_image_paths_resolve_inside_assets(template_data, assets_dir):
    template_data["elements"].append({"type": "image", "x": -5, "y": 20, "width": 20, "height": 20, "src": "logo.png"})
    image = compose(template_data, SAMSUNG, assets_dir).ops[-1]
    assert isinstance(image, ImageOp)
    assert image.path == Path(assets_dir) / "logo.png"
    assert image.x_mm == -5  # decorative artwork may extend past the edge; the PDF clips it
