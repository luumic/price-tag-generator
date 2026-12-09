"""Print jobs: pre-print checks and pagination (rules 8, 9, 24, 27)."""

import pytest

from app.config import BASE_DIR
from app.models.print_request import PrintRequest
from app.services.printing import PrintValidationError, prepare_print
from app.services.products import ProductRepository
from app.services.template_validation import validate_template

SAMSUNG = "samsung-galaxy-s25-fe-128-white"
IPHONE = "apple-iphone-18-pro-max-256-burgundy"
AIRPODS = "apple-airpods-5-white"


@pytest.fixture
def catalog():
    return ProductRepository(BASE_DIR / "samples" / "products.json").list()


def request(*items: tuple[str, int], **options) -> PrintRequest:
    return PrintRequest(
        template_id="minimal",
        items=[{"product_id": pid, "copies": copies} for pid, copies in items],
        **options,
    )


def prepare(template_data, assets_dir, catalog, req, max_tags=5000):
    template = validate_template(template_data, assets_dir=assets_dir)
    return prepare_print(template, catalog, req, max_tags=max_tags, assets_dir=assets_dir)


def issues_of(template_data, assets_dir, catalog, req, max_tags=5000):
    with pytest.raises(PrintValidationError) as exc_info:
        prepare(template_data, assets_dir, catalog, req, max_tags)
    return exc_info.value.issues


def test_tags_follow_the_requested_order(template_data, assets_dir, catalog):
    job = prepare(template_data, assets_dir, catalog, request((SAMSUNG, 2), (IPHONE, 1)))
    assert [slot.item for page in job.pages for slot in page.slots] == [SAMSUNG, SAMSUNG, IPHONE]


def test_each_product_is_composed_once_however_many_copies(template_data, assets_dir, catalog):
    job = prepare(template_data, assets_dir, catalog, request((SAMSUNG, 40), (IPHONE, 1), (SAMSUNG, 2)))
    assert set(job.composed) == {SAMSUNG, IPHONE}
    assert job.tag_count == 43
    assert [len(p.slots) for p in job.pages] == [27, 16]


def test_print_options_reach_the_grid(template_data, assets_dir, catalog):
    job = prepare(template_data, assets_dir, catalog, request((SAMSUNG, 1), margin_mm=5, gap_x_mm=2, gap_y_mm=3))
    spec = job.grid.spec
    assert (spec.margin_mm, spec.gap_x_mm, spec.gap_y_mm) == (5, 2, 3)
    assert (job.pages[0].slots[0].x_mm, job.pages[0].slots[0].y_mm) == (5, 5)


def test_unknown_products_are_reported_once_each(template_data, assets_dir, catalog):
    issues = issues_of(template_data, assets_dir, catalog, request(("nope", 3), (SAMSUNG, 1), ("nope", 2), ("gone", 1)))
    assert [(i.product_id, i.reason) for i in issues] == [("nope", "unknown product"), ("gone", "unknown product")]


def test_missing_qr_data_names_the_product_and_field(template_data, assets_dir, catalog):
    catalog[0] = catalog[0].model_copy(update={"qr_data": None})
    issues = issues_of(template_data, assets_dir, catalog, request((SAMSUNG, 5)))
    assert [(i.product_id, i.element, i.field, i.reason) for i in issues] == [
        (SAMSUNG, "elements[2]", "qr_data", "missing value")
    ]


def test_same_product_prints_with_a_design_without_qr(template_data, assets_dir, catalog):
    catalog[0] = catalog[0].model_copy(update={"qr_data": None})
    del template_data["elements"][2]
    job = prepare(template_data, assets_dir, catalog, request((SAMSUNG, 5)))
    assert job.tag_count == 5


def test_all_problems_are_reported_together(template_data, assets_dir, catalog):
    catalog[0] = catalog[0].model_copy(update={"qr_data": None, "name": None})
    template_data["size"] = {"width": 50, "height": 30}
    issues = issues_of(
        template_data, assets_dir, catalog,
        request((SAMSUNG, 3), ("nope", 1), (IPHONE, 2), margin_mm=95),
        max_tags=4,
    )
    reasons = [(i.product_id, i.field, i.reason.split(":")[0]) for i in issues]
    assert reasons == [
        (None, None, "6 tags requested; the limit is 4 per request"),
        (None, None, "layout error"),
        (SAMSUNG, "name", "missing value"),
        (SAMSUNG, "qr_data", "missing value"),
        ("nope", None, "unknown product"),
    ]


def test_tag_limit_counts_the_sum_of_copies(template_data, assets_dir, catalog):
    prepare(template_data, assets_dir, catalog, request((SAMSUNG, 3), (IPHONE, 2)), max_tags=5)
    issues = issues_of(template_data, assets_dir, catalog, request((SAMSUNG, 3), (IPHONE, 3)), max_tags=5)
    assert issues[0].reason == "6 tags requested; the limit is 5 per request"


def test_tag_too_large_for_the_margins_is_a_layout_error(template_data, assets_dir, catalog):
    template_data["size"] = {"width": 200, "height": 30}
    for element in template_data["elements"]:
        element["x"] = 0
    issues = issues_of(template_data, assets_dir, catalog, request((SAMSUNG, 1)))
    assert issues[0].reason.startswith("layout error: a 200 × 30 mm tag does not fit")


def test_centimetre_template_is_laid_out_in_millimetres(template_data, assets_dir, catalog):
    template_data.update(unit="cm", size={"width": 5, "height": 3})
    template_data["elements"] = [{"type": "qr", "x": 3.4, "y": 1.2, "size": 1.6}]
    job = prepare(template_data, assets_dir, catalog, request((SAMSUNG, 4)))
    assert (job.grid.tag_width_mm, job.grid.tag_height_mm) == (50, 30)
    assert job.pages[0].slots[1].x_mm == 60
