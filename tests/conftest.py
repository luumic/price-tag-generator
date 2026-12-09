import copy
import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from fastapi.testclient import TestClient

from app.config import BASE_DIR, Settings
from app.main import create_app

MINIMAL_TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "id": "minimal",
    "name": "Minimal",
    "unit": "mm",
    "size": {"width": 50, "height": 30},
    "elements": [
        {
            "type": "text",
            "x": 2, "y": 2, "width": 46, "height": 8,
            "overflow": "wrap", "max_lines": 2,
            "font_size_pt": 8, "min_font_size_pt": 6, "bold": True, "align": "center",
            "content": [{"field": "name"}],
        },
        {
            "type": "stack",
            "x": 2, "y": 12, "width": 30, "height": 8, "gap": 1,
            "children": [
                {"type": "text", "font_size_pt": 12, "bold": True,
                 "content": [{"field": "price_with_tariff", "format": "thousands"}]},
                {"type": "text", "font_size_pt": 12, "content": "₸"},
            ],
        },
        {"type": "qr", "x": 34, "y": 12, "size": 16},
    ],
}


@pytest.fixture
def template_data() -> dict[str, Any]:
    """A fresh, valid template dict that a test may modify."""
    return copy.deepcopy(MINIMAL_TEMPLATE)


@pytest.fixture
def templates_dir(tmp_path: Path) -> Path:
    path = tmp_path / "templates"
    path.mkdir()
    return path


@pytest.fixture
def assets_dir(tmp_path: Path) -> Path:
    path = tmp_path / "assets"
    path.mkdir()
    (path / "icons").mkdir()
    (path / "icons" / "phone.svg").write_text(VALID_SVG, encoding="utf-8")
    (path / "logo.png").write_bytes(valid_png())
    return path


VALID_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10' viewBox='0 0 10 10'>"
    "<rect width='10' height='10' fill='#882FCE'/></svg>"
)


def valid_png(size: tuple[int, int] = (4, 4)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "#882FCE").save(buffer, format="PNG")
    return buffer.getvalue()


def write_template(directory: Path, data: dict[str, Any], filename: str | None = None) -> Path:
    path = directory / (filename or f"{data['id']}.json")
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def settings(templates_dir: Path, assets_dir: Path) -> Settings:
    return Settings(
        products_file=BASE_DIR / "samples" / "products.json",
        templates_dir=templates_dir,
        assets_dir=assets_dir,
        admin_username=TEST_USERNAME,
        admin_password=TEST_PASSWORD,
        session_secret="test-session-secret",
        _env_file=None,
    )


TEST_USERNAME = "editor"
TEST_PASSWORD = "correct horse battery staple"


@pytest.fixture
def anon_client(settings: Settings) -> TestClient:
    """Signed out."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def client(anon_client: TestClient) -> TestClient:
    """Signed in as the editor account."""
    sign_in(anon_client)
    return anon_client


def sign_in(test_client: TestClient) -> None:
    response = test_client.post("/api/auth/login", json={"username": TEST_USERNAME, "password": TEST_PASSWORD})
    assert response.status_code == 200, response.text
