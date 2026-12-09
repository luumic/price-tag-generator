"""Preview an unsaved template draft as an inline PDF, and QR images for the editor."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.auth import UserDep
from app.dependencies import ProductRepositoryDep, SettingsDep
from app.formatting import FORMATTERS
from app.models.product import PRODUCT_FIELDS
from app.services.printing import render_preview
from app.services.render.qr import QrDataTooLongError, qr_matrix
from app.services.template_validation import validate_template

router = APIRouter(prefix="/api", tags=["editor"])


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Raw JSON, validated by the same rules as saved templates, so errors carry the same
    # field paths (e.g. elements[2].x) whether they come from preview or save.
    template: Any
    product_id: Annotated[str, Field(strict=True, min_length=1)]
    cut_lines: Annotated[bool, Field(strict=True)] = True


@router.post(
    "/preview",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "One tag, shown inline"},
        401: {"description": "Sign in required"},
        422: {"description": "The draft is invalid or cannot be printed for this product"},
    },
)
def preview(
    body: PreviewRequest, catalog: ProductRepositoryDep, settings: SettingsDep, _: UserDep
) -> Response:
    """Renders the draft for one product without saving anything."""
    template = validate_template(body.template, assets_dir=settings.assets_dir)
    pdf = render_preview(
        template, catalog.list(), body.product_id, assets_dir=settings.assets_dir, cut_lines=body.cut_lines
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="preview-{template.id}.pdf"',
            "Cache-Control": "no-store",
        },
    )


_HEX = r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$"


@router.get("/qr.svg", response_class=Response, responses={200: {"content": {"image/svg+xml": {}}}})
def qr_svg(
    _: UserDep,
    data: Annotated[str, Query(min_length=1, max_length=4000)],
    error_correction: Annotated[str, Query(pattern="^[LMQH]$")] = "M",
    quiet_zone_modules: Annotated[int, Query(ge=4, le=40)] = 4,
    color: Annotated[str, Query(pattern=_HEX)] = "#000000",
    # "none" is a transparent background, as `"background": null` is in a template.
    background: Annotated[str, Query(pattern=r"^(?:#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}|none)$")] = "#FFFFFF",
) -> Response:
    """The QR code the PDF would contain, drawn on the fly for the editor canvas. Nothing is stored."""
    try:
        matrix = qr_matrix(data, error_correction)
    except QrDataTooLongError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    size = len(matrix) + 2 * quiet_zone_modules
    q = quiet_zone_modules
    path = "".join(
        f"M{x + q} {y + q}h1v1h-1z" for y, row in enumerate(matrix) for x, dark in enumerate(row) if dark
    )
    back = f'<rect width="{size}" height="{size}" fill="{background}"/>' if background != "none" else ""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
        f'{back}<path d="{path}" fill="{color}"/></svg>'
    )
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})


class FieldInfo(BaseModel):
    path: str
    kind: str  # "number" or "text"


class FormatterInfo(BaseModel):
    name: str
    kind: str


class EditorSchema(BaseModel):
    fields: list[FieldInfo]
    formatters: list[FormatterInfo]


def _kind(python_type: type) -> str:
    return "number" if python_type in (int, float) else "text"


@router.get("/editor/fields", response_model=EditorSchema)
def editor_fields() -> EditorSchema:
    """Product fields a template can bind to, and the formatters each kind accepts."""
    return EditorSchema(
        fields=[FieldInfo(path=path, kind=_kind(t)) for path, t in PRODUCT_FIELDS.items()],
        formatters=[FormatterInfo(name=name, kind=_kind(f.applies_to)) for name, f in FORMATTERS.items()],
    )
