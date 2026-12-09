"""Product catalog (rules 7 and 29)."""

import json
from pathlib import Path

import pytest

from app.config import BASE_DIR
from app.formatting import NBSP, format_thousands
from app.models.product import PRODUCT_FIELDS
from app.services.products import ProductCatalogError, ProductRepository


def catalog(tmp_path: Path, products: object) -> ProductRepository:
    path = tmp_path / "products.json"
    path.write_text(json.dumps(products, ensure_ascii=False), encoding="utf-8")
    return ProductRepository(path)


def test_sample_catalog_loads():
    products = ProductRepository(BASE_DIR / "samples" / "products.json").list()
    assert [p.id for p in products] == [
        "samsung-galaxy-s25-fe-128-white",
        "apple-iphone-18-pro-max-256-burgundy",
        "apple-airpods-5-white",
    ]
    samsung = products[0]
    assert samsung.get_field("installment.monthly_payment") == 69166
    assert samsung.get_field("qr_data") == "https://activ.kz/shop/shorturl/yvFZiX/"


def test_only_id_is_required(tmp_path):
    (product,) = catalog(tmp_path, [{"id": "bare"}]).list()
    assert product.name is None
    assert product.get_field("qr_data") is None
    assert product.get_field("installment.months") is None  # absent parent -> None


def test_missing_id_is_rejected(tmp_path):
    with pytest.raises(ProductCatalogError, match=r"\[0\]\.id"):
        catalog(tmp_path, [{"name": "No id"}]).list()


def test_duplicate_ids_are_rejected(tmp_path):
    with pytest.raises(ProductCatalogError, match="duplicate product ids.*dup"):
        catalog(tmp_path, [{"id": "dup"}, {"id": "other"}, {"id": "dup"}]).list()


@pytest.mark.parametrize(
    "product, field",
    [
        ({"id": "p", "price_with_tariff": "414996"}, "price_with_tariff"),
        ({"id": "p", "price_with_tariff": 414996.5}, "price_with_tariff"),
        ({"id": "p", "price_with_tariff": -1}, "price_with_tariff"),
        ({"id": "p", "qr_data": 123}, "qr_data"),
        ({"id": "p", "installment": {"months": 0}}, "installment.months"),
        ({"id": "p", "tariff": {"internet_gb": True}}, "tariff.internet_gb"),
    ],
)
def test_present_fields_are_type_checked(tmp_path, product, field):
    with pytest.raises(ProductCatalogError, match=rf"\[0\]\.{field}"):
        catalog(tmp_path, [product]).list()


def test_catalog_must_be_a_list(tmp_path):
    with pytest.raises(ProductCatalogError):
        catalog(tmp_path, {"id": "p"}).list()


def test_invalid_json_is_reported(tmp_path):
    path = tmp_path / "products.json"
    path.write_text("[{", encoding="utf-8")
    with pytest.raises(ProductCatalogError, match="not valid JSON"):
        ProductRepository(path).list()


def test_get_by_id(tmp_path):
    repo = catalog(tmp_path, [{"id": "a"}, {"id": "b", "name": "B"}])
    assert repo.get("b").name == "B"
    assert repo.get("missing") is None


def test_product_fields_registry():
    assert PRODUCT_FIELDS["installment.monthly_payment"] is int
    assert PRODUCT_FIELDS["qr_data"] is str
    assert "installment" not in PRODUCT_FIELDS  # only leaf values are printable


@pytest.mark.parametrize(
    "value, expected",
    [(0, "0"), (999, "999"), (9990, "9 990"), (69166, "69 166"), (414990, "414 990"), (1234567, "1 234 567")],
)
def test_thousands_formatter(value, expected):
    assert format_thousands(value) == expected.replace(" ", NBSP)
