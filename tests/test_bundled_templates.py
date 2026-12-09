"""The templates shipped in templates/ must stay valid and print every sample product (rule 6)."""

import io

import pypdfium2
import pytest
import zxingcpp
from pypdf import PdfReader

from app.config import BASE_DIR
from app.models.print_request import PrintRequest
from app.services.printing import prepare_print, render_print
from app.services.products import ProductRepository
from app.services.templates import FileTemplateStore

STORE = FileTemplateStore(BASE_DIR / "templates", BASE_DIR / "assets")
PRODUCTS = ProductRepository(BASE_DIR / "samples" / "products.json").list()
SAMPLE_DESIGNS = {
    "qr-compact": (25, 28),           # samples/qr (19).pdf, declared in centimetres
    "installment-tariff": (84, 67.5),  # samples/qr (21).pdf
    "smartphone-bundle": (60, 85),     # samples/qr (23).pdf
}


def test_every_bundled_template_is_valid():
    entries = STORE.scan()
    assert [e.filename for e in entries if not e.available] == []
    assert set(SAMPLE_DESIGNS) <= {e.template.id for e in entries}


@pytest.mark.parametrize("template_id", sorted(SAMPLE_DESIGNS))
def test_sample_design_prints_all_products_with_scannable_qr_codes(template_id):
    template = STORE.get(template_id)
    request = PrintRequest(template_id=template_id, items=[{"product_id": p.id, "copies": 1} for p in PRODUCTS])
    job = prepare_print(template, PRODUCTS, request, max_tags=5000, assets_dir=BASE_DIR / "assets")
    assert (job.grid.tag_width_mm, job.grid.tag_height_mm) == pytest.approx(SAMPLE_DESIGNS[template_id])

    pdf = render_print(job)
    assert len(PdfReader(io.BytesIO(pdf)).pages) == 1
    image = pypdfium2.PdfDocument(pdf)[0].render(scale=4).to_pil()
    decoded = sorted(result.text for result in zxingcpp.read_barcodes(image))
    assert decoded == sorted(p.qr_data for p in PRODUCTS)


def test_installment_design_shows_prices_terms_and_kazakh_text():
    template = STORE.get("installment-tariff")
    request = PrintRequest(template_id="installment-tariff", items=[{"product_id": PRODUCTS[0].id, "copies": 1}])
    job = prepare_print(template, PRODUCTS, request, max_tags=5000, assets_dir=BASE_DIR / "assets")
    text = PdfReader(io.BytesIO(render_print(job))).pages[0].extract_text().replace(" ", " ")
    for expected in ["69 166 x 6", "120мин", "30 ГБ", "414 996", "414 990", "₸", "0 - 0 - 6",
                     "Басқа желілерге", "Тарифсіз", "Барлық бөліп төлеу"]:
        assert expected in text, expected
