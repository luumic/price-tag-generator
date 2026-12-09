"""Sign-in, sign-out, and authentication on every write operation."""

import time

import pytest
from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE, SessionSigner
from app.config import Settings
from app.main import create_app
from tests.conftest import TEST_PASSWORD, TEST_USERNAME, sign_in, write_template


def test_sign_in_sets_an_http_only_cookie(anon_client):
    response = anon_client.post("/api/auth/login", json={"username": TEST_USERNAME, "password": TEST_PASSWORD})
    assert response.status_code == 200
    assert response.json() == {"username": TEST_USERNAME}
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert anon_client.get("/api/auth/me").json() == {"username": TEST_USERNAME}


@pytest.mark.parametrize(
    ("username", "password"),
    [(TEST_USERNAME, "wrong"), ("someone", TEST_PASSWORD), ("", ""), (TEST_USERNAME, TEST_PASSWORD + " ")],
)
def test_wrong_credentials_are_refused(anon_client, username, password):
    response = anon_client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert anon_client.get("/api/auth/me").status_code == 401


def test_sign_out_ends_the_session(client, template_data):
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/templates", json=template_data).status_code == 401


def test_without_a_configured_password_nobody_can_sign_in(templates_dir, assets_dir):
    settings = Settings(templates_dir=templates_dir, assets_dir=assets_dir, _env_file=None)
    with TestClient(create_app(settings)) as test_client:
        response = test_client.post("/api/auth/login", json={"username": "admin", "password": ""})
        assert response.status_code == 401


# --- every write is refused without a valid session ---------------------------------------


def _write_requests(template_data):
    moved = {**template_data, "name": "Changed"}
    return [
        ("post", "/api/templates", {"json": template_data}),
        ("put", "/api/templates/minimal", {"json": moved}),
        ("put", "/api/templates/does-not-exist", {"json": moved}),
        ("post", "/api/preview", {"json": {"template": template_data, "product_id": "apple-airpods-5-white"}}),
    ]


def _snapshot(directory):
    return {p.name: p.read_bytes() for p in sorted(directory.iterdir())}


@pytest.mark.parametrize("index", range(4))
def test_signed_out_writes_are_refused(anon_client, templates_dir, template_data, index):
    write_template(templates_dir, template_data)
    before = _snapshot(templates_dir)
    method, url, kwargs = _write_requests(template_data)[index]
    response = getattr(anon_client, method)(url, **kwargs)
    assert response.status_code == 401
    assert _snapshot(templates_dir) == before


@pytest.mark.parametrize(
    "cookie",
    [
        "garbage",
        "a.b",
        SessionSigner("another-secret", 3600).issue(TEST_USERNAME),
        SessionSigner("test-session-secret", 3600).issue(TEST_USERNAME, now=time.time() - 7200),
    ],
    ids=["garbage", "malformed", "wrong-secret", "expired"],
)
def test_forged_or_expired_sessions_are_refused(anon_client, templates_dir, template_data, cookie):
    anon_client.cookies.set(SESSION_COOKIE, cookie)
    assert anon_client.post("/api/templates", json=template_data).status_code == 401
    assert not (templates_dir / "minimal.json").exists()


def test_tampered_session_is_refused(client, template_data):
    token = client.cookies.get(SESSION_COOKIE)
    payload, signature = token.split(".")
    client.cookies.set(SESSION_COOKIE, f"{payload}x.{signature}")
    assert client.post("/api/templates", json=template_data).status_code == 401


def test_cross_site_writes_are_refused(client, template_data):
    response = client.post("/api/templates", json=template_data, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    same_site = client.post("/api/templates", json=template_data, headers={"Origin": "http://testserver"})
    assert same_site.status_code == 201


def test_reading_and_printing_stay_open(anon_client, templates_dir, template_data):
    write_template(templates_dir, template_data)
    assert anon_client.get("/api/templates").status_code == 200
    assert anon_client.get("/api/templates/minimal").status_code == 200
    response = anon_client.post(
        "/api/print", json={"template_id": "minimal", "items": [{"product_id": "apple-airpods-5-white", "copies": 1}]}
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"


def test_editor_page_requires_sign_in(anon_client):
    response = anon_client.get("/editor", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"
    assert anon_client.get("/login").status_code == 200
    sign_in(anon_client)
    page = anon_client.get("/editor")
    assert page.status_code == 200 and "Content-Security-Policy" in page.headers
    assert anon_client.get("/login", follow_redirects=False).headers["location"] == "/editor"


def test_documented_demo_password_matches_env_example():
    from app.auth import DEMO_PASSWORD
    from app.config import BASE_DIR

    example = (BASE_DIR / ".env.example").read_text(encoding="utf-8")
    assert f"APP_ADMIN_PASSWORD={DEMO_PASSWORD}\n" in example
    assert DEMO_PASSWORD in (BASE_DIR / "README.md").read_text(encoding="utf-8")
