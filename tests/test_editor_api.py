"""Editor operations: update a template, preview a draft, QR images and artwork."""

import copy
import json
import shutil
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from app.config import BASE_DIR, Settings
from app.main import create_app
from app.services.printing import PREVIEW_MARGIN_MM
from tests.conftest import TEST_PASSWORD, TEST_USERNAME, write_template

PRODUCT = "apple-airpods-5-white"
MM_PER_PT = 25.4 / 72


def snapshot(directory: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(directory.iterdir())}


# --- update ---------------------------------------------------------------------------------


def test_update_replaces_the_template_and_keeps_every_other_field(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    draft = client.get("/api/templates/minimal").json()
    original = copy.deepcopy(draft)
    draft["elements"][1]["x"] = 4.5  # move the price stack
    draft["elements"][1]["y"] = 14

    response = client.put("/api/templates/minimal", json=draft)
    assert response.status_code == 200

    saved = client.get("/api/templates/minimal").json()
    assert (saved["elements"][1]["x"], saved["elements"][1]["y"]) == (4.5, 14)
    # Everything except the position is unchanged, the price binding and format included.
    for key in ("x", "y"):
        saved["elements"][1].pop(key)
        original["elements"][1].pop(key)
    assert saved == original
    price = saved["elements"][1]["children"][0]["content"][0]
    assert price == {"field": "price_with_tariff", "format": "thousands"}


def test_update_stores_the_draft_as_sent(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    template_data["elements"][2]["background"] = None
    template_data["description"] = "Прозрачный фон QR"
    assert client.put("/api/templates/minimal", json=template_data).status_code == 200
    stored = json.loads((templates_dir / "minimal.json").read_text(encoding="utf-8"))
    assert stored == template_data


def test_update_unknown_template_returns_404(client, templates_dir, template_data):
    template_data["id"] = "unknown"
    assert client.put("/api/templates/unknown", json=template_data).status_code == 404
    assert not (templates_dir / "unknown.json").exists()


def test_create_existing_template_returns_409(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    assert client.post("/api/templates", json=template_data).status_code == 409


def test_update_cannot_change_the_id(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    renamed = {**template_data, "id": "renamed"}
    response = client.put("/api/templates/minimal", json=renamed)
    assert response.status_code == 422
    assert [e["field"] for e in response.json()["detail"]["errors"]] == ["id"]
    assert sorted(p.name for p in templates_dir.iterdir()) == ["minimal.json"]


def test_failed_update_leaves_the_previous_template_usable(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    before = snapshot(templates_dir)
    broken = copy.deepcopy(template_data)
    broken["elements"][0]["x"] = 45  # text now runs past the tag edge
    broken["elements"][2]["size"] = -1

    response = client.put("/api/templates/minimal", json=broken)
    assert response.status_code == 422
    fields = {e["field"] for e in response.json()["detail"]["errors"]}
    assert "elements[2].size" in fields

    assert snapshot(templates_dir) == before
    printed = client.post("/api/print", json={"template_id": "minimal", "items": [{"product_id": PRODUCT, "copies": 1}]})
    assert printed.status_code == 200


def test_bounds_errors_from_update_name_the_element(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    template_data["elements"][0]["x"] = 45
    errors = client.put("/api/templates/minimal", json=template_data).json()["detail"]["errors"]
    assert any(e["field"].startswith("elements[0].") for e in errors)


# --- preview ----------------------------------------------------------------------------------


def preview(client: TestClient, template: dict, product_id: str = PRODUCT, **extra):
    return client.post("/api/preview", json={"template": template, "product_id": product_id, **extra})


def test_preview_returns_an_inline_pdf(client, template_data):
    response = preview(client, template_data)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content.startswith(b"%PDF")
    page = pdfium.PdfDocument(response.content)[0]
    width_mm, height_mm = (v * MM_PER_PT for v in page.get_size())
    assert width_mm == pytest.approx(50 + 2 * PREVIEW_MARGIN_MM, abs=0.01)
    assert height_mm == pytest.approx(30 + 2 * PREVIEW_MARGIN_MM, abs=0.01)


def test_preview_of_a_new_draft_creates_nothing(client, templates_dir, template_data):
    template_data["id"] = "brand-new"
    assert preview(client, template_data).status_code == 200
    assert snapshot(templates_dir) == {}
    assert client.get("/api/templates/brand-new").status_code == 404


def test_preview_of_an_edited_template_does_not_overwrite_it(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    before = snapshot(templates_dir)
    draft = copy.deepcopy(template_data)
    draft["elements"][2]["x"] = 30
    assert preview(client, draft).status_code == 200
    assert snapshot(templates_dir) == before
    assert client.get("/api/templates/minimal").json()["elements"][2]["x"] == 34


def test_preview_reports_template_errors_by_field(client, templates_dir, template_data):
    template_data["elements"][2]["x"] = 40  # QR now past the right edge
    response = preview(client, template_data)
    assert response.status_code == 422
    assert "elements[2].size" in {e["field"] for e in response.json()["detail"]["errors"]}
    assert snapshot(templates_dir) == {}


def test_preview_reports_print_problems_for_the_product(client, template_data):
    response = preview(client, template_data, product_id="no-such-product")
    assert response.status_code == 422
    assert response.json()["detail"]["errors"][0]["reason"] == "unknown product"


def test_preview_request_rejects_unknown_keys(client, template_data):
    assert preview(client, template_data, save=True).status_code == 422


# --- QR images and artwork for the editor canvas -------------------------------------------


def test_qr_svg_is_generated_on_request(client):
    response = client.get("/api/qr.svg", params={"data": "https://example.com/p/1", "color": "#5C3887"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert 'fill="#5C3887"' in response.text and 'fill="#FFFFFF"' in response.text
    transparent = client.get("/api/qr.svg", params={"data": "x", "background": "none"}).text
    assert "<rect" not in transparent


@pytest.mark.parametrize("params", [{"data": "x", "color": "#FFF\"/><script>"}, {"data": "x", "background": "#FFFFFF\"x"}, {"data": ""}])
def test_qr_svg_rejects_bad_parameters(client, params):
    assert client.get("/api/qr.svg", params=params).status_code == 422


def test_qr_svg_requires_sign_in(anon_client):
    assert anon_client.get("/api/qr.svg", params={"data": "x"}).status_code == 401


def test_assets_are_served_for_the_canvas(anon_client):
    response = anon_client.get("/assets/icons/phone.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "sandbox" in response.headers["content-security-policy"]


@pytest.mark.parametrize("path", ["../tests/conftest.py", "icons/missing.svg", "%2e%2e/secret.png", "logo.txt"])
def test_assets_outside_the_folder_are_not_served(anon_client, path):
    assert anon_client.get(f"/assets/{path}").status_code == 404


# --- acceptance: move the installment amount on the qr (21).pdf design -----------------------


@pytest.fixture
def real_client(tmp_path):
    templates = tmp_path / "templates"
    templates.mkdir()
    shutil.copy(BASE_DIR / "templates" / "installment-tariff.json", templates)
    settings = Settings(
        templates_dir=templates,
        assets_dir=BASE_DIR / "assets",
        admin_username=TEST_USERNAME,
        admin_password=TEST_PASSWORD,
        session_secret="test-session-secret",
        _env_file=None,
    )
    with TestClient(create_app(settings)) as test_client:
        test_client.post("/api/auth/login", json={"username": TEST_USERNAME, "password": TEST_PASSWORD})
        test_client.templates_dir = templates
        yield test_client


def text_position_in_tag(pdf: bytes, text: str, margin_mm: float) -> tuple[float, float]:
    """Top-left of `text` on the first page, in mm from the first tag's top-left corner."""
    page = pdfium.PdfDocument(pdf)[0]
    textpage = page.get_textpage()
    found = textpage.search(text).get_next()
    assert found, f"{text!r} not found in the PDF"
    left, _bottom, _right, top = textpage.get_charbox(found[0])
    page_height = page.get_size()[1]
    return left * MM_PER_PT - margin_mm, (page_height - top) * MM_PER_PT - margin_mm


def find_installment_stack(template: dict) -> int:
    for i, element in enumerate(template["elements"]):
        for child in element.get("children", []):
            for segment in child.get("content", []) if isinstance(child.get("content"), list) else []:
                if isinstance(segment, dict) and segment.get("field") == "installment.monthly_payment":
                    return i
    raise AssertionError("installment amount not found")


def test_move_installment_amount_preview_save_and_print(real_client):
    # Monthly payment of apple-airpods-5-white in the thousands format, then the months.
    # pdfium reads the no-break space back as a plain space.
    amount = "8 001 x 12"
    original = real_client.get("/api/templates/installment-tariff").json()
    index = find_installment_stack(original)
    saved_before = snapshot(real_client.templates_dir)

    original_pdf = preview(real_client, original).content
    x0, y0 = text_position_in_tag(original_pdf, amount, PREVIEW_MARGIN_MM)

    draft = copy.deepcopy(original)
    draft["elements"][index]["y"] = 20.5  # dragged down by 15 mm
    preview_pdf = preview(real_client, draft).content
    px, py = text_position_in_tag(preview_pdf, amount, PREVIEW_MARGIN_MM)
    assert px == pytest.approx(x0, abs=0.05)
    assert py == pytest.approx(y0 + 15, abs=0.05)

    # Preview saved nothing: the template still has the original position.
    assert snapshot(real_client.templates_dir) == saved_before
    assert real_client.get("/api/templates/installment-tariff").json()["elements"][index]["y"] == 5.5

    assert real_client.put("/api/templates/installment-tariff", json=draft).status_code == 200
    reopened = real_client.get("/api/templates/installment-tariff").json()
    assert reopened["elements"][index]["y"] == 20.5
    assert reopened["elements"][index]["children"][0]["content"][0] == {
        "field": "installment.monthly_payment", "format": "thousands"
    }

    printed = real_client.post(
        "/api/print", json={"template_id": "installment-tariff", "items": [{"product_id": PRODUCT, "copies": 1}]}
    )
    assert printed.status_code == 200
    qx, qy = text_position_in_tag(printed.content, amount, 10)
    assert (qx, qy) == (pytest.approx(px, abs=0.05), pytest.approx(py, abs=0.05))
