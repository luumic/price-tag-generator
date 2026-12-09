"""Template schema and validation rules (rules 3, 4, 5, 15, 16, 17, 20, 21, 22, 25)."""

import os
from pathlib import Path
from typing import Any

import pytest

from app.models.template import FieldSegment, StackElement, TextElement, TextSegment
from app.services.template_validation import TemplateValidationError, validate_template


def errors_of(data: Any, assets_dir: Path, filename: str | None = None) -> dict[str, str]:
    with pytest.raises(TemplateValidationError) as exc_info:
        validate_template(data, assets_dir=assets_dir, filename=filename)
    return {e.field: e.message for e in exc_info.value.errors}


def test_minimal_template_is_valid(template_data, assets_dir):
    template = validate_template(template_data, assets_dir=assets_dir, filename="minimal.json")
    assert template.id == "minimal"
    assert template.unit == "mm"
    assert isinstance(template.elements[1], StackElement)


def test_centimetres_are_accepted(template_data, assets_dir):
    template_data.update(unit="cm", size={"width": 5, "height": 3})
    template_data["elements"] = [
        {"type": "text", "x": 0.2, "y": 0.2, "width": 4.6, "height": 0.8, "font_size_pt": 8, "content": "Hi"}
    ]
    assert validate_template(template_data, assets_dir=assets_dir).unit == "cm"


@pytest.mark.parametrize("unit", ["in", "pt", "MM", None])
def test_other_units_are_rejected(template_data, assets_dir, unit):
    template_data["unit"] = unit
    assert "unit" in errors_of(template_data, assets_dir)


def test_schema_version_must_be_1(template_data, assets_dir):
    template_data["schema_version"] = 2
    assert "schema_version" in errors_of(template_data, assets_dir)


def test_unknown_top_level_keys_are_rejected(template_data, assets_dir):
    template_data["colour"] = "#FFFFFF"
    assert "colour" in errors_of(template_data, assets_dir)


def test_non_object_is_rejected(assets_dir):
    assert "(template)" in errors_of([1, 2], assets_dir)


@pytest.mark.parametrize("size", [{"width": 0, "height": 30}, {"width": 50, "height": -1}, {"width": "50", "height": 30}])
def test_tag_size_must_be_positive_numbers(template_data, assets_dir, size):
    template_data["size"] = size
    errors = errors_of(template_data, assets_dir)
    assert any(field.startswith("size.") for field in errors)


def test_all_errors_are_reported_together(template_data, assets_dir):
    template_data["schema_version"] = 3
    template_data["unit"] = "in"
    template_data["elements"][0]["font_size_pt"] = -1
    errors = errors_of(template_data, assets_dir)
    assert {"schema_version", "unit", "elements[0].font_size_pt"} <= errors.keys()


# --- IDs (rule 22) ------------------------------------------------------------------------


@pytest.mark.parametrize("template_id", ["a", "price-tag-2", "0day", "x" * 64])
def test_valid_ids(template_data, assets_dir, template_id):
    template_data["id"] = template_id
    assert validate_template(template_data, assets_dir=assets_dir).id == template_id


@pytest.mark.parametrize(
    "template_id",
    ["", "Installment", "-lead", "under_score", "dot.ted", "../escape", "a/b", "a b", "ünïcode", "x" * 65, 42],
)
def test_invalid_ids(template_data, assets_dir, template_id):
    template_data["id"] = template_id
    assert "id" in errors_of(template_data, assets_dir)


@pytest.mark.parametrize("template_id", ["con", "prn", "aux", "nul", "com0", "com9", "lpt1", "lpt0"])
def test_windows_reserved_names_are_rejected_on_every_platform(template_data, assets_dir, template_id):
    template_data["id"] = template_id
    assert "reserved Windows device name" in errors_of(template_data, assets_dir)["id"]


def test_id_must_match_filename(template_data, assets_dir):
    errors = errors_of(template_data, assets_dir, filename="other.json")
    assert "must match the filename" in errors["id"]


def test_invalid_id_is_not_also_reported_as_filename_mismatch(template_data, assets_dir):
    template_data["id"] = "Bad"
    errors = errors_of(template_data, assets_dir, filename="bad.json")
    assert "must match the filename" not in errors["id"]


# --- Elements and their required fields (rule 5) ------------------------------------------


def test_unknown_element_type_is_rejected(template_data, assets_dir):
    template_data["elements"].append({"type": "circle", "x": 0, "y": 0})
    assert "does not match any of the expected tags" in errors_of(template_data, assets_dir)["elements[3]"]


def test_type_decides_required_fields(template_data, assets_dir):
    template_data["elements"] = [{"type": "qr", "x": 1, "y": 1}]  # no size
    assert "elements[0].size" in errors_of(template_data, assets_dir)


def test_elements_must_not_be_empty(template_data, assets_dir):
    template_data["elements"] = []
    assert "elements" in errors_of(template_data, assets_dir)


def test_shapes_must_be_visible(template_data, assets_dir):
    template_data["elements"].append({"type": "rect", "x": 0, "y": 0, "width": 5, "height": 5})
    assert "invisible" in errors_of(template_data, assets_dir)["elements[3]"]


def test_rect_with_fill_and_radius(template_data, assets_dir):
    template_data["elements"].append(
        {"type": "rect", "x": 0, "y": 0, "width": 50, "height": 30, "fill": "#8B2FC9", "corner_radius": 1.5}
    )
    validate_template(template_data, assets_dir=assets_dir)


@pytest.mark.parametrize("color", ["red", "#FFF", "#GGGGGG", "8B2FC9"])
def test_colours_must_be_hex(template_data, assets_dir, color):
    template_data["elements"][0]["color"] = color
    assert "elements[0].color" in errors_of(template_data, assets_dir)


# --- Text content: fixed text + fields + formatters (rule 4) ------------------------------


def test_content_string_shorthand(template_data, assets_dir):
    template_data["elements"][0]["content"] = "Без тарифа"
    element = validate_template(template_data, assets_dir=assets_dir).elements[0]
    assert element.content == [TextSegment(text="Без тарифа")]


def test_content_mixes_fixed_text_and_fields(template_data, assets_dir):
    template_data["elements"][0]["content"] = [
        {"field": "installment.monthly_payment", "format": "thousands"},
        " ₸/month",
    ]
    element = validate_template(template_data, assets_dir=assets_dir).elements[0]
    assert element.content == [
        FieldSegment(field="installment.monthly_payment", format="thousands"),
        TextSegment(text=" ₸/month"),
    ]


def test_unknown_product_field_is_rejected(template_data, assets_dir):
    template_data["elements"][0]["content"] = [{"field": "nme"}]
    assert "unknown product field 'nme'" in errors_of(template_data, assets_dir)["elements[0].content[0].field"]


def test_unknown_formatter_is_rejected(template_data, assets_dir):
    template_data["elements"][0]["content"] = [{"field": "price_with_tariff", "format": "currency"}]
    assert "elements[0].content[0].format" in errors_of(template_data, assets_dir)


def test_thousands_formatter_needs_a_number_field(template_data, assets_dir):
    template_data["elements"][0]["content"] = [{"field": "name", "format": "thousands"}]
    message = errors_of(template_data, assets_dir)["elements[0].content[0].format"]
    assert "needs a number field" in message


def test_field_usages_lists_every_product_field(template_data, assets_dir):
    template = validate_template(template_data, assets_dir=assets_dir)
    usages = {(u.element, u.field) for u in template.field_usages()}
    assert usages == {
        ("elements[0]", "name"),
        ("elements[1].children[0]", "price_with_tariff"),
        ("elements[2]", "qr_data"),
    }


# --- Text overflow (rule 15) --------------------------------------------------------------


def test_overflow_defaults_to_single_line(template_data, assets_dir):
    del template_data["elements"][0]["overflow"]
    del template_data["elements"][0]["max_lines"]
    element = validate_template(template_data, assets_dir=assets_dir).elements[0]
    assert isinstance(element, TextElement)
    assert element.overflow == "single_line"


def test_single_line_rejects_explicit_line_breaks(template_data, assets_dir):
    template_data["elements"][0].update(overflow="single_line", max_lines=None, content="ай\nмес")
    assert "line breaks" in errors_of(template_data, assets_dir)["elements[0].content"]


def test_wrap_allows_explicit_line_breaks(template_data, assets_dir):
    template_data["elements"][0]["content"] = "ай\nмес"
    validate_template(template_data, assets_dir=assets_dir)


def test_single_line_rejects_max_lines_above_1(template_data, assets_dir):
    template_data["elements"][0]["overflow"] = "single_line"
    assert "elements[0].max_lines" in errors_of(template_data, assets_dir)


def test_min_font_size_cannot_exceed_font_size(template_data, assets_dir):
    template_data["elements"][0]["min_font_size_pt"] = 9
    assert "must not exceed" in errors_of(template_data, assets_dir)["elements[0].min_font_size_pt"]


def test_single_line_may_shrink(template_data, assets_dir):
    template_data["elements"][1]["children"][0]["min_font_size_pt"] = 8
    validate_template(template_data, assets_dir=assets_dir)


# --- Stack (rules 2, 16) ------------------------------------------------------------------


def test_stack_supports_alignment_and_two_line_label(template_data, assets_dir):
    stack = template_data["elements"][1]
    stack["align"] = "center"
    stack["children"].append(
        {"type": "text", "overflow": "wrap", "max_lines": 2, "width": 4, "font_size_pt": 6, "content": "ай мес"}
    )
    element = validate_template(template_data, assets_dir=assets_dir).elements[1]
    assert isinstance(element, StackElement)
    assert element.align == "center"
    assert len(element.children) == 3


def test_wrapped_text_in_stack_needs_width(template_data, assets_dir):
    template_data["elements"][1]["children"].append(
        {"type": "text", "overflow": "wrap", "max_lines": 2, "font_size_pt": 6, "content": "ай мес"}
    )
    assert "needs a width" in errors_of(template_data, assets_dir)["elements[1].children[2].width"]


def test_stack_rejects_unsupported_children(template_data, assets_dir):
    template_data["elements"][1]["children"].append({"type": "qr", "size": 5})
    assert "elements[1].children[2]" in errors_of(template_data, assets_dir)


def test_stack_rejects_invalid_alignment(template_data, assets_dir):
    template_data["elements"][1]["align"] = "justify"
    assert "elements[1].align" in errors_of(template_data, assets_dir)


# --- Tag edges (rule 17) ------------------------------------------------------------------


def test_text_must_fit_inside_the_tag(template_data, assets_dir):
    template_data["elements"][0]["width"] = 49  # x=2 -> ends at 51 > 50
    assert "past the tag width" in errors_of(template_data, assets_dir)["elements[0].width"]


def test_negative_position_for_text_is_rejected(template_data, assets_dir):
    template_data["elements"][0]["y"] = -1
    assert "elements[0].y" in errors_of(template_data, assets_dir)


def test_qr_including_quiet_zone_must_fit(template_data, assets_dir):
    template_data["elements"][2]["y"] = 15  # 15 + 16 > 30
    assert "quiet zone" in errors_of(template_data, assets_dir)["elements[2].size"]


def test_stack_must_fit_inside_the_tag(template_data, assets_dir):
    template_data["elements"][1]["x"] = 25  # 25 + 30 > 50
    assert "elements[1].width" in errors_of(template_data, assets_dir)


def test_decorative_shapes_may_extend_past_the_edge(template_data, assets_dir):
    template_data["elements"].insert(
        0, {"type": "ellipse", "x": 5, "y": 15, "width": 40, "height": 40, "fill": "#BEDC4F"}
    )
    validate_template(template_data, assets_dir=assets_dir)


def test_text_exactly_on_the_edge_fits(template_data, assets_dir):
    template_data["elements"][0].update(x=0, y=0, width=50, height=10)
    validate_template(template_data, assets_dir=assets_dir)


# --- QR (rules 12, 20) --------------------------------------------------------------------


def test_qr_defaults(template_data, assets_dir):
    qr = validate_template(template_data, assets_dir=assets_dir).elements[2]
    assert (qr.field, qr.quiet_zone_modules, qr.error_correction) == ("qr_data", 4, "M")


def test_qr_quiet_zone_is_at_least_four_modules(template_data, assets_dir):
    template_data["elements"][2]["quiet_zone_modules"] = 2
    assert "elements[2].quiet_zone_modules" in errors_of(template_data, assets_dir)


def test_qr_field_must_be_text(template_data, assets_dir):
    template_data["elements"][2]["field"] = "price_with_tariff"
    assert "elements[2].field" in errors_of(template_data, assets_dir)


# --- Drawing units (rule 21) --------------------------------------------------------------


def test_point_fields_have_explicit_names(template_data, assets_dir):
    template_data["elements"][0]["font_size"] = 8
    assert "elements[0].font_size" in errors_of(template_data, assets_dir)


# --- Assets (rule 25) ---------------------------------------------------------------------


def image(src: str) -> dict[str, Any]:
    return {"type": "image", "x": 0, "y": 0, "width": 5, "height": 5, "src": src}


@pytest.mark.parametrize("src", ["icons/phone.svg", "logo.png"])
def test_existing_assets_are_accepted(template_data, assets_dir, src):
    template_data["elements"].append(image(src))
    validate_template(template_data, assets_dir=assets_dir)


def test_images_in_a_stack_are_checked(template_data, assets_dir):
    template_data["elements"][1]["children"].insert(
        0, {"type": "image", "src": "missing.svg", "width": 3, "height": 3}
    )
    assert "asset not found" in errors_of(template_data, assets_dir)["elements[1].children[0].src"]


def test_missing_asset_is_reported(template_data, assets_dir):
    template_data["elements"].append(image("icons/missing.svg"))
    assert "asset not found" in errors_of(template_data, assets_dir)["elements[3].src"]


@pytest.mark.parametrize(
    "src", ["../secret.png", "icons/../../secret.png", "/etc/logo.png", "C:/logo.png", "icons\\phone.svg", "./logo.png"]
)
def test_disallowed_asset_paths_are_rejected(template_data, assets_dir, src):
    template_data["elements"].append(image(src))
    assert "elements[3].src" in errors_of(template_data, assets_dir)


@pytest.mark.parametrize("src", ["logo.jpg", "logo", "notes.txt"])
def test_only_png_and_svg_are_accepted(template_data, assets_dir, src):
    template_data["elements"].append(image(src))
    assert ".png or .svg" in errors_of(template_data, assets_dir)["elements[3].src"]


def test_symlink_escaping_assets_is_rejected(template_data, assets_dir, tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"\x89PNG")
    link = assets_dir / "escape.png"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("creating symlinks is not permitted on this system")
    template_data["elements"].append(image("escape.png"))
    assert "outside the assets folder" in errors_of(template_data, assets_dir)["elements[3].src"]


@pytest.mark.parametrize("src", ["icons/\x00phone.svg", "logo\n.png", "a\x7f.png"])
def test_asset_paths_with_control_characters_are_rejected(template_data, assets_dir, src):
    template_data["elements"].append(image(src))
    assert "control characters" in errors_of(template_data, assets_dir)["elements[3].src"]


def test_overlong_asset_path_is_rejected(template_data, assets_dir):
    template_data["elements"].append(image("a/" * 120 + "x.png"))
    assert "at most" in errors_of(template_data, assets_dir)["elements[3].src"]


def test_asset_name_too_long_for_the_filesystem_is_an_error_not_a_crash(template_data, assets_dir):
    # 190 Cyrillic letters are within the length limit but 380 bytes in UTF-8, above the
    # 255-byte name limit of common filesystems (os.stat raises ENAMETOOLONG on Linux).
    template_data["elements"].append(image("ж" * 190 + ".png"))
    message = errors_of(template_data, assets_dir)["elements[3].src"]
    assert "cannot be opened" in message or "asset not found" in message


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        ("broken.png", b"\x89PNG\r\n\x1a\n", "is not a valid PNG image"),
        ("photo.png", b"\xff\xd8\xff\xe0" + b"\x00" * 64, "is not a"),
        ("broken.svg", b"not an svg", "is not a valid SVG image"),
        ("empty.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "is not a valid SVG image"),
    ],
)
def test_unreadable_assets_are_rejected(template_data, assets_dir, filename, content, expected):
    (assets_dir / filename).write_bytes(content)
    template_data["elements"].append(image(filename))
    assert expected in errors_of(template_data, assets_dir)["elements[3].src"]


def test_jpeg_named_png_is_rejected(template_data, assets_dir):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buffer, format="JPEG")
    (assets_dir / "photo.png").write_bytes(buffer.getvalue())
    template_data["elements"].append(image("photo.png"))
    assert "not a PNG file (found JPEG)" in errors_of(template_data, assets_dir)["elements[3].src"]


def test_replacing_an_asset_is_noticed(template_data, assets_dir):
    template_data["elements"].append(image("logo.png"))
    validate_template(template_data, assets_dir=assets_dir)
    (assets_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    assert "elements[3].src" in errors_of(template_data, assets_dir)


def test_fixed_text_the_font_cannot_draw_is_rejected(template_data, assets_dir):
    template_data["elements"][0].update(bold=False, content=["Скидка 😀 ", {"field": "name"}])
    message = errors_of(template_data, assets_dir)["elements[0].content"]
    assert "U+1F600" in message
    assert "regular font" in message


def test_fixed_text_in_a_stack_is_checked_with_its_weight(template_data, assets_dir):
    template_data["elements"][1]["children"][0] = {"type": "text", "font_size_pt": 12, "bold": True, "content": "★"}
    message = errors_of(template_data, assets_dir)["elements[1].children[0].content"]
    assert "bold font" in message and "U+2605" in message


def test_kazakh_letters_and_tenge_are_accepted(template_data, assets_dir):
    template_data["elements"][0]["content"] = "Әә Ғғ Ққ Ңң Өө Ұұ Үү Һһ Іі ₸"
    template_data["elements"][0]["bold"] = True
    validate_template(template_data, assets_dir=assets_dir)


@pytest.mark.parametrize("bold", ["true", 1, None])
def test_bold_must_be_a_boolean(template_data, assets_dir, bold):
    template_data["elements"][0]["bold"] = bold
    assert "elements[0].bold" in errors_of(template_data, assets_dir)
