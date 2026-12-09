"""Print jobs: pre-print checks, then rendering (rules 8, 9, 13, 14, 24, 27)."""

from dataclasses import dataclass
from pathlib import Path

from app.models.print_request import PrintItem, PrintRequest
from app.models.product import Product
from app.models.template import Template
from app.services.layout import (
    Grid,
    LayoutError,
    Page,
    PageSpec,
    compute_grid,
    paginate,
    to_mm,
)
from app.services.render.compose import Op, compose_tag
from app.services.render.pdf import render_pdf


@dataclass(frozen=True)
class PrintIssue:
    """One reason the request cannot be printed. Fields that do not apply are None."""

    reason: str
    product_id: str | None = None
    element: str | None = None
    field: str | None = None


class PrintValidationError(Exception):
    def __init__(self, issues: list[PrintIssue]) -> None:
        super().__init__("; ".join(issue.reason for issue in issues))
        self.issues = issues


@dataclass(frozen=True)
class PreparedPrint:
    template: Template
    grid: Grid
    pages: list[Page[str]]
    composed: dict[str, list[Op]]
    cut_lines: bool

    @property
    def tag_count(self) -> int:
        return sum(len(page.slots) for page in self.pages)


def prepare_print(
    template: Template,
    catalog: list[Product],
    request: PrintRequest,
    *,
    max_tags: int,
    assets_dir: Path,
    page: PageSpec | None = None,
) -> PreparedPrint:
    """Check everything before rendering and report all problems together (rule 27).

    Each product is composed once, however many copies are requested, so every issue is
    reported once and the same drawing is reused for every copy. `page` replaces the A4
    page and the request's margins (used by the preview).
    """
    issues: list[PrintIssue] = []

    total = sum(item.copies for item in request.items)
    if total > max_tags:
        issues.append(PrintIssue(f"{total} tags requested; the limit is {max_tags} per request"))

    grid: Grid | None = None
    try:
        spec = page or PageSpec(
            margin_mm=request.margin_mm, gap_x_mm=request.gap_x_mm, gap_y_mm=request.gap_y_mm
        )
        grid = compute_grid(
            to_mm(template.size.width, template.unit), to_mm(template.size.height, template.unit), spec
        )
    except LayoutError as exc:
        issues.append(PrintIssue(f"layout error: {exc}"))

    products = {product.id: product for product in catalog}
    composed: dict[str, list[Op]] = {}
    for product_id in dict.fromkeys(item.product_id for item in request.items):
        product = products.get(product_id)
        if product is None:
            issues.append(PrintIssue("unknown product", product_id=product_id))
            continue
        tag = compose_tag(template, product, assets_dir)
        issues.extend(PrintIssue(i.reason, product_id, i.element, i.field) for i in tag.issues)
        composed[product_id] = tag.ops

    if issues:
        raise PrintValidationError(issues)
    assert grid is not None
    sequence = [item.product_id for item in request.items for _ in range(item.copies)]
    return PreparedPrint(template, grid, paginate(sequence, grid), composed, request.cut_lines)


def render_print(prepared: PreparedPrint) -> bytes:
    spec = prepared.grid.spec
    return render_pdf(
        prepared.pages,
        prepared.composed,
        tag_width_mm=prepared.grid.tag_width_mm,
        tag_height_mm=prepared.grid.tag_height_mm,
        page_width_mm=spec.width_mm,
        page_height_mm=spec.height_mm,
        cut_lines=prepared.cut_lines,
        title=f"Price tags: {prepared.template.name or prepared.template.id}",
    )


# White space around the tag on a preview page, in millimetres.
PREVIEW_MARGIN_MM = 5.0


def preview_page(template: Template) -> PageSpec:
    """A page just large enough for one tag, so the browser's PDF viewer shows it big."""
    width = to_mm(template.size.width, template.unit)
    height = to_mm(template.size.height, template.unit)
    return PageSpec(
        margin_mm=PREVIEW_MARGIN_MM,
        width_mm=width + 2 * PREVIEW_MARGIN_MM,
        height_mm=height + 2 * PREVIEW_MARGIN_MM,
    )


def render_preview(
    template: Template,
    catalog: list[Product],
    product_id: str,
    *,
    assets_dir: Path,
    cut_lines: bool = True,
) -> bytes:
    """One tag for one product, through the same checks and renderer as printing."""
    request = PrintRequest(template_id=template.id, items=[PrintItem(product_id=product_id, copies=1)], cut_lines=cut_lines)
    prepared = prepare_print(
        template, catalog, request, max_tags=1, assets_dir=assets_dir, page=preview_page(template)
    )
    return render_print(prepared)
