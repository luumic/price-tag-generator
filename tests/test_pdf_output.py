"""The real PDF: page size, physical tag size, embedded font, text and scannable QR codes."""

import io
import re

import pypdfium2
import pytest
import zxingcpp
from pypdf import PdfReader

from app.config import BASE_DIR
from app.formatting import NBSP
from app.models.print_request import PrintRequest
from app.services.printing import prepare_print, render_print
from app.services.products import ProductRepository
from app.services.render.compose import mm_to_pt
from app.services.template_validation import validate_template

A4_PT = (595.2756, 841.8898)
PRODUCTS = ProductRepository(BASE_DIR / "samples" / "products.json").list()
QR_URLS = {p.id: p.qr_data for p in PRODUCTS}


def render(template_data, assets_dir, items, **options) -> bytes:
    template = validate_template(template_data, assets_dir=assets_dir)
    req = PrintRequest(
        template_id=template.id,
        items=[{"product_id": pid, "copies": copies} for pid, copies in items],
        **options,
    )
    return render_print(prepare_print(template, PRODUCTS, req, max_tags=5000, assets_dir=assets_dir))


@pytest.fixture
def three_products(template_data, assets_dir) -> bytes:
    return render(template_data, assets_dir, [(p.id, 1) for p in PRODUCTS])


def test_pages_are_exactly_a4(template_data, assets_dir):
    pdf = PdfReader(io.BytesIO(render(template_data, assets_dir, [(PRODUCTS[0].id, 30)])))
    assert len(pdf.pages) == 2  # 27 per page
    for page in pdf.pages:
        assert (float(page.mediabox.width), float(page.mediabox.height)) == pytest.approx(A4_PT, abs=0.01)


def test_tags_are_drawn_at_their_physical_size(three_products):
    content = PdfReader(io.BytesIO(three_products)).pages[0].get_contents().get_data().decode("latin-1")
    rects = {(round(float(w), 2), round(float(h), 2))
             for w, h in re.findall(r"[-\d.]+ [-\d.]+ ([-\d.]+) ([-\d.]+) re", content)}
    assert (round(mm_to_pt(50), 2), round(mm_to_pt(30), 2)) in rects  # 50 × 30 mm


def test_font_is_embedded(three_products):
    page = PdfReader(io.BytesIO(three_products)).pages[0]
    fonts = page["/Resources"]["/Font"]
    names = {str(fonts[key].get_object()["/BaseFont"]) for key in fonts}
    assert any("NotoSans" in name for name in names)
    for key in fonts:
        descendant = fonts[key].get_object()
        descriptor = descendant.get("/FontDescriptor")
        if descriptor is not None:
            assert "/FontFile2" in descriptor.get_object()  # TrueType program is embedded


def test_text_and_formatted_prices_are_in_the_pdf(three_products):
    text = PdfReader(io.BytesIO(three_products)).pages[0].extract_text()
    for product in PRODUCTS:
        assert product.name.split(",")[0].split()[0] in text
    flat = text.replace(NBSP, " ")
    assert "414 996" in flat and "910 008" in flat and "96 012" in flat
    assert "₸" in text


def test_kazakh_text_survives_into_the_pdf(template_data, assets_dir):
    template_data["elements"].append({
        "type": "text", "x": 2, "y": 21, "width": 30, "height": 8, "overflow": "wrap", "max_lines": 2,
        "font_size_pt": 6, "content": "Барлық бөліп төлеу нұсқалары",
    })
    text = PdfReader(io.BytesIO(render(template_data, assets_dir, [(PRODUCTS[0].id, 1)]))).pages[0].extract_text()
    assert "Барлық" in text and "нұсқалары" in text


def decode_qr_codes(pdf_bytes: bytes, page_index: int = 0) -> list[str]:
    page = pypdfium2.PdfDocument(pdf_bytes)[page_index]
    image = page.render(scale=4).to_pil()
    return [result.text for result in zxingcpp.read_barcodes(image)]


def test_qr_codes_scan_back_to_each_products_url(three_products):
    assert sorted(decode_qr_codes(three_products)) == sorted(QR_URLS.values())


def test_coloured_qr_on_transparent_background_still_scans(template_data, assets_dir):
    template_data["elements"][2].update(color="#5B3A8E", background=None)
    pdf = render(template_data, assets_dir, [(PRODUCTS[1].id, 1)])
    assert decode_qr_codes(pdf) == [QR_URLS[PRODUCTS[1].id]]


def test_identical_qr_codes_are_drawn_once_and_reused(template_data, assets_dir):
    pdf = render(template_data, assets_dir, [(PRODUCTS[0].id, 20), (PRODUCTS[1].id, 5)])
    xobjects = PdfReader(io.BytesIO(pdf)).pages[0]["/Resources"]["/XObject"]
    assert len(xobjects) == 2  # one form per distinct QR code, not one per tag


def test_cut_lines_can_be_turned_off(template_data, assets_dir):
    def dashed(pdf: bytes) -> bool:
        return "[2 2] 0 d" in PdfReader(io.BytesIO(pdf)).pages[0].get_contents().get_data().decode("latin-1")

    assert dashed(render(template_data, assets_dir, [(PRODUCTS[0].id, 1)]))
    assert not dashed(render(template_data, assets_dir, [(PRODUCTS[0].id, 1)], cut_lines=False))


def test_artwork_outside_the_tag_is_clipped(template_data, assets_dir):
    # A huge black ellipse extending far beyond the tag must not paint the neighbouring area.
    template_data["elements"].insert(0, {
        "type": "ellipse", "x": -40, "y": -40, "width": 130, "height": 110, "fill": "#000000",
    })
    pdf = render(template_data, assets_dir, [(PRODUCTS[0].id, 1)], cut_lines=False)
    image = pypdfium2.PdfDocument(pdf)[0].render(scale=1).to_pil().convert("L")
    px_per_mm = image.width / 210
    inside = image.getpixel((int(12 * px_per_mm), int(25 * px_per_mm)))     # within the tag
    outside = image.getpixel((int(80 * px_per_mm), int(25 * px_per_mm)))    # right of the 50 mm tag
    assert inside < 50 and outside > 200


def test_svg_and_png_artwork_render(template_data, assets_dir):
    from PIL import Image

    Image.new("RGB", (8, 8), "#FF0000").save(assets_dir / "red.png")
    (assets_dir / "box.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'>"
        "<rect width='10' height='10' fill='#0000FF'/></svg>", encoding="utf-8")
    template_data["elements"] += [
        {"type": "image", "x": 2, "y": 20, "width": 8, "height": 8, "src": "red.png"},
        {"type": "image", "x": 12, "y": 20, "width": 8, "height": 8, "src": "box.svg"},
    ]
    pdf = render(template_data, assets_dir, [(PRODUCTS[0].id, 1)], cut_lines=False)
    image = pypdfium2.PdfDocument(pdf)[0].render(scale=2).to_pil().convert("RGB")
    px_per_mm = image.width / 210
    red = image.getpixel((int((10 + 6) * px_per_mm), int((10 + 24) * px_per_mm)))
    blue = image.getpixel((int((10 + 16) * px_per_mm), int((10 + 24) * px_per_mm)))
    assert red[0] > 200 and red[2] < 60
    assert blue[2] > 200 and blue[0] < 60
