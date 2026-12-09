"""The editor's two pages: sign-in and the template editor (plain HTML, CSS and JavaScript)."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.auth import current_user
from app.dependencies import SettingsDep
from app.models.template import check_asset_path

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

router = APIRouter(include_in_schema=False)

# The pages load scripts and styles from /static only. The preview PDF opens from a blob: URL
# in a frame; that document inherits this policy, and browsers draw PDFs as embedded objects.
_HTML_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; frame-src 'self' blob:; "
        "object-src 'self' blob:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


def _page(name: str) -> Response:
    return FileResponse(WEB_DIR / name, media_type="text/html; charset=utf-8", headers=_HTML_HEADERS)


@router.get("/")
def root() -> Response:
    return RedirectResponse("/editor", status_code=303)


@router.get("/login")
def login_page(request: Request) -> Response:
    if current_user(request) is not None:
        return RedirectResponse("/editor", status_code=303)
    return _page("login.html")


@router.get("/editor")
def editor_page(request: Request) -> Response:
    if current_user(request) is None:
        return RedirectResponse("/login", status_code=303)
    return _page("editor.html")


# Artwork is shown inside <img>, where SVG scripts never run; this policy also stops them
# if someone opens the file directly.
_ASSET_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-cache",
}


@router.get("/assets/{src:path}")
def asset(src: str, settings: SettingsDep) -> Response:
    """Template artwork, so the editor shows the same images the PDF uses (rule 25 paths)."""
    try:
        check_asset_path(src)
        root = settings.assets_dir.resolve()
        target = (root / src).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(src)
    except (ValueError, OSError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "asset not found") from None
    media_type = "image/svg+xml" if target.suffix.lower() == ".svg" else "image/png"
    return FileResponse(target, media_type=media_type, headers=_ASSET_HEADERS)
