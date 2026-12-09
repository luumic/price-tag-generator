"""Turns a template + product into positioned drawing operations, collecting every issue.

All operation coordinates are millimetres relative to the tag's top-left corner, with y
pointing down. Font sizes and stroke widths stay in points. The PDF drawer does nothing
but paint these operations, so a tag that composes without issues is exactly what prints.
"""

from dataclasses import dataclass, field
from pathlib import Path

from app.formatting import format_value
from app.models.product import Product
from app.models.template import (
    EllipseElement,
    FieldSegment,
    HAlign,
    ImageElement,
    QrElement,
    RectElement,
    StackElement,
    StackImage,
    StackText,
    Template,
    TextElement,
    TextSegment,
    TextStyle,
    VAlign,
)
from app.services.layout import MM_PER_UNIT
from app.services.render.fonts import cap_height_em, missing_characters, string_width_pt
from app.services.render.qr import QrDataTooLongError, qr_matrix
from app.services.render.text import FittedText, fit_text

MM_PER_PT = 25.4 / 72
_STACK_SHRINK_STEP = 0.01
_EPSILON_MM = 1e-6


def pt_to_mm(value: float) -> float:
    return value * MM_PER_PT


def mm_to_pt(value: float) -> float:
    return value / MM_PER_PT


# --- drawing operations -----------------------------------------------------------------


@dataclass(frozen=True)
class TextRun:
    """One line of text. `baseline_mm` is measured from the tag's top edge."""

    text: str
    x_mm: float
    baseline_mm: float
    font_size_pt: float
    bold: bool
    color: str


@dataclass(frozen=True)
class RectOp:
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    fill: str | None
    stroke: str | None
    stroke_width_pt: float
    dash_pt: tuple[float, ...] | None
    corner_radius_mm: float = 0.0


@dataclass(frozen=True)
class EllipseOp:
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    fill: str | None
    stroke: str | None
    stroke_width_pt: float
    dash_pt: tuple[float, ...] | None


@dataclass(frozen=True)
class ImageOp:
    path: Path
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    fit: str


@dataclass(frozen=True)
class QrOp:
    data: str
    x_mm: float
    y_mm: float
    size_mm: float
    color: str
    background: str | None
    error_correction: str
    quiet_zone_modules: int


Op = TextRun | RectOp | EllipseOp | ImageOp | QrOp


@dataclass(frozen=True)
class Issue:
    """Why a product cannot be printed with this template (rule 27)."""

    element: str
    field: str | None
    reason: str


@dataclass
class ComposedTag:
    ops: list[Op] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


def compose_tag(template: Template, product: Product, assets_dir: Path) -> ComposedTag:
    return _Composer(template, product, assets_dir).run()


# --- composition ------------------------------------------------------------------------


def _align_offset(align: HAlign, available: float, used: float) -> float:
    if align == "center":
        return (available - used) / 2
    if align == "right":
        return available - used
    return 0.0


def _valign_offset(valign: VAlign, available: float, used: float) -> float:
    if valign == "center":
        return (available - used) / 2
    if valign == "bottom":
        return available - used
    return 0.0


def _preview(text: str, limit: int = 40) -> str:
    flat = text.replace("\n", " ")
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


@dataclass
class _StackItem:
    index: int
    width_mm: float
    height_mm: float
    text: str | None = None
    style: StackText | None = None
    fitted: FittedText | None = None
    image: StackImage | None = None


class _Composer:
    def __init__(self, template: Template, product: Product, assets_dir: Path) -> None:
        self.template = template
        self.product = product
        self.assets_dir = assets_dir
        self.scale = MM_PER_UNIT[template.unit]
        self.unit = template.unit
        self.result = ComposedTag()

    def mm(self, value: float) -> float:
        return value * self.scale

    def issue(self, element: str, field_path: str | None, reason: str) -> None:
        self.result.issues.append(Issue(element, field_path, reason))

    def run(self) -> ComposedTag:
        for i, element in enumerate(self.template.elements):
            where = f"elements[{i}]"
            if isinstance(element, TextElement):
                self._text(element, where)
            elif isinstance(element, StackElement):
                self._stack(element, where)
            elif isinstance(element, QrElement):
                self._qr(element, where)
            elif isinstance(element, ImageElement):
                self.result.ops.append(
                    ImageOp(
                        self.assets_dir / element.src,
                        self.mm(element.x), self.mm(element.y),
                        self.mm(element.width), self.mm(element.height),
                        element.fit,
                    )
                )
            elif isinstance(element, RectElement):
                self.result.ops.append(
                    RectOp(
                        self.mm(element.x), self.mm(element.y),
                        self.mm(element.width), self.mm(element.height),
                        element.fill, element.stroke, element.stroke_width_pt,
                        tuple(element.dash_pt) if element.dash_pt else None,
                        self.mm(element.corner_radius),
                    )
                )
            elif isinstance(element, EllipseElement):
                self.result.ops.append(
                    EllipseOp(
                        self.mm(element.x), self.mm(element.y),
                        self.mm(element.width), self.mm(element.height),
                        element.fill, element.stroke, element.stroke_width_pt,
                        tuple(element.dash_pt) if element.dash_pt else None,
                    )
                )
        return self.result

    # --- text -----------------------------------------------------------------------------

    def _resolve(self, style: TextStyle, where: str) -> str | None:
        """Join fixed text and formatted product values. None (with issues) if anything is wrong."""
        parts: list[str] = []
        ok = True
        for segment in style.content:
            if isinstance(segment, TextSegment):
                parts.append(segment.text)
                continue
            assert isinstance(segment, FieldSegment)
            value = self.product.get_field(segment.field)
            if value is None or (isinstance(value, str) and not value.strip()):
                self.issue(where, segment.field, "missing value")
                ok = False
                continue
            text = format_value(value, segment.format)
            if style.overflow == "single_line" and ("\n" in text or "\r" in text):
                self.issue(where, segment.field, "value contains a line break, but the element is single-line")
                ok = False
                continue
            parts.append(text)
        if not ok:
            return None
        text = "".join(parts)
        missing = missing_characters(text, style.bold)
        if missing:
            self.issue(where, None, f"characters not in the bundled font: {' '.join(missing)}")
            return None
        return text

    def _lines(self, fitted: FittedText, style: TextStyle, x_mm: float, width_mm: float, top_mm: float) -> None:
        """Emit one TextRun per line. Each line's cap height is centred in its line box."""
        cap = cap_height_em(style.bold) * fitted.font_size_pt
        for i, (line, line_width_pt) in enumerate(zip(fitted.lines, fitted.line_widths_pt)):
            if not line:
                continue
            baseline_pt = i * fitted.line_height_pt + (fitted.line_height_pt + cap) / 2
            line_x = x_mm + _align_offset(style.align, width_mm, pt_to_mm(line_width_pt))
            self.result.ops.append(
                TextRun(line, line_x, top_mm + pt_to_mm(baseline_pt), fitted.font_size_pt, style.bold, style.color)
            )

    def _no_fit(self, where: str, text: str, style: TextStyle, box: str) -> None:
        smallest = style.min_font_size_pt or style.font_size_pt
        lines = "on one line" if style.overflow == "single_line" else f"in {style.max_lines or 'the available'} line(s)"
        self.issue(where, None, f"text '{_preview(text)}' does not fit {lines} in {box} even at {smallest:g} pt")

    def _text(self, element: TextElement, where: str) -> None:
        text = self._resolve(element, where)
        if text is None:
            return
        width, height = self.mm(element.width), self.mm(element.height)
        fitted = fit_text(
            text,
            bold=element.bold,
            font_size_pt=element.font_size_pt,
            min_font_size_pt=element.min_font_size_pt,
            overflow=element.overflow,
            max_lines=element.max_lines,
            line_height=element.line_height,
            max_width_pt=mm_to_pt(width),
            max_height_pt=mm_to_pt(height),
        )
        if fitted is None:
            self._no_fit(where, text, element, f"{element.width:g} × {element.height:g} {self.unit}")
            return
        top = self.mm(element.y) + _valign_offset(element.valign, height, pt_to_mm(fitted.height_pt))
        self._lines(fitted, element, self.mm(element.x), width, top)

    # --- stack (rules 2 and 16) -------------------------------------------------------------

    def _stack(self, stack: StackElement, where: str) -> None:
        stack_w, stack_h = self.mm(stack.width), self.mm(stack.height)
        gap = self.mm(stack.gap)
        items: list[_StackItem] = []
        ok = True

        for j, child in enumerate(stack.children):
            child_where = f"{where}.children[{j}]"
            if isinstance(child, StackImage):
                items.append(_StackItem(j, self.mm(child.width), self.mm(child.height), image=child))
                continue
            text = self._resolve(child, child_where)
            if text is None:
                ok = False
                continue
            item = _StackItem(j, 0.0, 0.0, text=text, style=child)
            if child.overflow == "wrap":
                assert child.width is not None
                fitted = fit_text(
                    text, bold=child.bold, font_size_pt=child.font_size_pt,
                    min_font_size_pt=child.min_font_size_pt, overflow="wrap",
                    max_lines=child.max_lines, line_height=child.line_height,
                    max_width_pt=mm_to_pt(self.mm(child.width)), max_height_pt=mm_to_pt(stack_h),
                )
                if fitted is None:
                    self._no_fit(child_where, text, child, f"{child.width:g} {self.unit} wide, {stack.height:g} {self.unit} high")
                    ok = False
                    continue
                item.fitted = fitted
                item.width_mm = self.mm(child.width)
                item.height_mm = pt_to_mm(fitted.height_pt)
            items.append(item)
        if not ok:
            return

        if not self._fit_single_lines(stack, items, stack_w, stack_h, gap, where):
            return

        total = sum(item.width_mm for item in items) + gap * (len(items) - 1)
        x = self.mm(stack.x) + _align_offset(stack.align, stack_w, total)
        for item in items:
            top = self.mm(stack.y) + _valign_offset(stack.valign, stack_h, item.height_mm)
            if item.image is not None:
                self.result.ops.append(
                    ImageOp(self.assets_dir / item.image.src, x, top, item.width_mm, item.height_mm, item.image.fit)
                )
            else:
                assert item.fitted is not None and item.style is not None
                self._lines(item.fitted, item.style, x, item.width_mm, top)
            x += item.width_mm + gap

    def _fit_single_lines(
        self, stack: StackElement, items: list[_StackItem], stack_w: float, stack_h: float, gap: float, where: str
    ) -> bool:
        """Size single-line children so the whole group fits the stack width.

        All single-line children shrink by a common factor, each stopping at its own
        min_font_size_pt, so the group keeps its proportions while it fits.
        """
        singles = [it for it in items if it.style is not None and it.style.overflow == "single_line"]
        fixed = sum(it.width_mm for it in items if it not in singles) + gap * (len(items) - 1)
        factor = 1.0
        while True:
            for it in singles:
                assert it.style is not None and it.text is not None
                style = it.style
                minimum = style.min_font_size_pt or style.font_size_pt
                size = max(minimum, style.font_size_pt * factor)
                width_pt = string_width_pt(it.text, style.bold, size)
                line_height_pt = size * style.line_height
                it.fitted = FittedText((it.text,), size, (width_pt,), line_height_pt)
                it.width_mm = pt_to_mm(width_pt)
                it.height_mm = pt_to_mm(line_height_pt)
            total = fixed + sum(it.width_mm for it in singles)
            at_minimum = all(
                it.fitted.font_size_pt <= (it.style.min_font_size_pt or it.style.font_size_pt) + 1e-9
                for it in singles  # type: ignore[union-attr]
            )
            if total <= stack_w + _EPSILON_MM:
                break
            if at_minimum:
                self.issue(
                    where, None,
                    f"content is {total / self.scale:.2f} {self.unit} wide, but the stack is "
                    f"{stack.width:g} {self.unit} even at minimum font sizes",
                )
                return False
            factor -= _STACK_SHRINK_STEP

        ok = True
        for it in items:
            if it.height_mm > stack_h + _EPSILON_MM:
                self.issue(
                    f"{where}.children[{it.index}]", None,
                    f"is {it.height_mm / self.scale:.2f} {self.unit} high, but the stack is {stack.height:g} {self.unit}",
                )
                ok = False
        return ok

    # --- QR (rules 12 and 20) -------------------------------------------------------------

    def _qr(self, element: QrElement, where: str) -> None:
        data = self.product.get_field(element.field)
        if data is None or not str(data).strip():
            self.issue(where, element.field, "missing value")
            return
        try:
            qr_matrix(data, element.error_correction)
        except QrDataTooLongError as exc:
            self.issue(where, element.field, str(exc))
            return
        self.result.ops.append(
            QrOp(
                data, self.mm(element.x), self.mm(element.y), self.mm(element.size),
                element.color, element.background, element.error_correction, element.quiet_zone_modules,
            )
        )
