"""HTTP API (rule 30)."""

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import write_template


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


# --- products -----------------------------------------------------------------------------


def test_list_products(client):
    response = client.get("/api/products")
    assert response.status_code == 200
    assert len(response.json()) == 3


def test_get_product(client):
    body = client.get("/api/products/apple-airpods-5-white").json()
    assert body["price_with_tariff"] == 96012
    assert body["installment"] == {"monthly_payment": 8001, "months": 12}


def test_unknown_product_returns_404(client):
    assert client.get("/api/products/nope").status_code == 404


def test_invalid_catalog_returns_500_with_reason(settings, tmp_path):
    bad = tmp_path / "bad-products.json"
    bad.write_text(json.dumps([{"id": "a"}, {"id": "a"}]), encoding="utf-8")
    with TestClient(create_app(settings.model_copy(update={"products_file": bad}))) as client:
        response = client.get("/api/products")
    assert response.status_code == 500
    assert "duplicate product ids" in response.json()["detail"]


# --- templates ----------------------------------------------------------------------------


def test_list_templates_reports_available_and_unavailable(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    write_template(templates_dir, {**template_data, "id": "broken", "schema_version": 9})
    body = client.get("/api/templates").json()
    assert body["templates"] == [
        {"id": "minimal", "name": "Minimal", "description": None, "unit": "mm",
         "size": {"width": 50.0, "height": 30.0}}
    ]
    assert body["unavailable"][0]["filename"] == "broken.json"
    assert body["unavailable"][0]["template_id"] == "broken"
    assert body["unavailable"][0]["errors"][0]["field"] == "schema_version"


def test_get_template(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    body = client.get("/api/templates/minimal").json()
    assert body["id"] == "minimal"
    assert body["elements"][2]["type"] == "qr"


def test_get_unknown_template_returns_404(client):
    assert client.get("/api/templates/nope").status_code == 404


def test_upload_template(client, templates_dir, template_data):
    response = client.post("/api/templates", json=template_data)
    assert response.status_code == 201
    assert response.json()["id"] == "minimal"
    assert (templates_dir / "minimal.json").is_file()
    assert [t["id"] for t in client.get("/api/templates").json()["templates"]] == ["minimal"]


def test_upload_invalid_template_returns_field_errors(client, templates_dir, template_data):
    template_data["elements"][0]["font_size_pt"] = 0
    template_data["unit"] = "in"
    response = client.post("/api/templates", json=template_data)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["template_id"] == "minimal"
    assert {e["field"] for e in detail["errors"]} == {"unit", "elements[0].font_size_pt"}
    assert list(templates_dir.iterdir()) == []


def test_upload_non_object_returns_422(client):
    response = client.post("/api/templates", json=["not", "a", "template"])
    assert response.status_code == 422
    assert response.json()["detail"]["errors"][0]["field"] == "(template)"


def test_upload_without_body_returns_422(client):
    assert client.post("/api/templates").status_code == 422


def test_upload_existing_id_returns_409_and_keeps_original(client, template_data):
    assert client.post("/api/templates", json=template_data).status_code == 201
    response = client.post("/api/templates", json={**template_data, "name": "Replacement"})
    assert response.status_code == 409
    assert client.get("/api/templates/minimal").json()["name"] == "Minimal"


def test_invalid_templates_are_logged_at_startup(settings: Settings, templates_dir, template_data, caplog):
    write_template(templates_dir, {**template_data, "id": "broken", "unit": "in"})
    with caplog.at_level(logging.WARNING, logger="app.services.templates"):
        with TestClient(create_app(settings)):
            pass
    assert any("broken.json" in record.getMessage() and "unit" in record.getMessage() for record in caplog.records)


# --- print --------------------------------------------------------------------------------

SAMSUNG = "samsung-galaxy-s25-fe-128-white"
IPHONE = "apple-iphone-18-pro-max-256-burgundy"


def print_body(**overrides):
    body = {"template_id": "minimal", "items": [{"product_id": SAMSUNG, "copies": 2}, {"product_id": IPHONE, "copies": 1}]}
    body.update(overrides)
    return body


def test_print_returns_a_downloadable_pdf(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    response = client.post("/api/print", json=print_body())
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="price-tags-minimal.pdf"'
    assert response.content.startswith(b"%PDF-")


def test_print_unknown_template_returns_404(client):
    assert client.post("/api/print", json=print_body(template_id="nope")).status_code == 404


def test_print_with_invalid_template_returns_its_errors(client, templates_dir, template_data):
    write_template(templates_dir, {**template_data, "unit": "in"})
    response = client.post("/api/print", json=print_body())
    assert response.status_code == 422
    assert response.json()["detail"]["errors"][0]["field"] == "unit"


def test_print_reports_every_problem_together(client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    body = print_body(items=[{"product_id": "nope", "copies": 1}, {"product_id": SAMSUNG, "copies": 1}], margin_mm=95)
    response = client.post("/api/print", json=body)
    assert response.status_code == 422
    errors = response.json()["detail"]["errors"]
    assert [e["reason"].split(":")[0] for e in errors] == ["layout error", "unknown product"]
    assert errors[1] == {"reason": "unknown product", "product_id": "nope", "element": None, "field": None}


def test_print_limit_comes_from_settings(settings, templates_dir, template_data):
    write_template(templates_dir, template_data)
    with TestClient(create_app(settings.model_copy(update={"max_tags_per_request": 2}))) as client:
        response = client.post("/api/print", json=print_body())
    assert response.status_code == 422
    assert response.json()["detail"]["errors"][0]["reason"] == "3 tags requested; the limit is 2 per request"


@pytest.mark.parametrize(
    "overrides",
    [
        {"items": []},
        {"items": [{"product_id": SAMSUNG, "copies": 0}]},
        {"items": [{"product_id": SAMSUNG, "copies": -1}]},
        {"items": [{"product_id": SAMSUNG, "copies": 1.5}]},
        {"items": [{"product_id": SAMSUNG, "copies": "2"}]},
        {"margin_mm": -1},
        {"gap_x_mm": -0.5},
        {"gap_y_mm": "3"},
        {"cut_lines": "yes"},
        {"unknown_option": True},
    ],
)
def test_print_request_is_validated(client, templates_dir, template_data, overrides):
    write_template(templates_dir, template_data)
    assert client.post("/api/print", json=print_body(**overrides)).status_code == 422


def test_template_round_trips_with_explicit_nulls(client, template_data):
    # background: null means a transparent QR background; the API must not drop it.
    template_data["elements"][2]["background"] = None
    assert client.post("/api/templates", json=template_data).status_code == 201
    body = client.get("/api/templates/minimal").json()
    assert body["elements"][2]["background"] is None
    body["id"] = "minimal-copy"
    copy = client.post("/api/templates", json=body)
    assert copy.status_code == 201
    assert copy.json()["elements"][2]["background"] is None
