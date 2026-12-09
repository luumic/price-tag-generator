from fastapi import APIRouter, Response

from app.dependencies import ProductRepositoryDep, SettingsDep, TemplateStoreDep
from app.models.print_request import PrintRequest
from app.services.printing import prepare_print, render_print

router = APIRouter(prefix="/api", tags=["print"])


@router.post(
    "/print",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The price tags as an A4 PDF"},
        404: {"description": "Unknown template"},
        422: {"description": "The request cannot be printed; every problem is listed"},
    },
)
def print_tags(
    request: PrintRequest,
    store: TemplateStoreDep,
    catalog: ProductRepositoryDep,
    settings: SettingsDep,
) -> Response:
    """Generates the PDF during the request. Synchronous, so FastAPI runs it in its thread pool (rule 13)."""
    template = store.get(request.template_id)  # one validated version for the whole PDF (rule 23)
    prepared = prepare_print(
        template,
        catalog.list(),
        request,
        max_tags=settings.max_tags_per_request,
        assets_dir=settings.assets_dir,
    )
    pdf = render_print(prepared)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="price-tags-{template.id}.pdf"'},
    )
