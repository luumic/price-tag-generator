"""Paints composed tags onto A4 pages with ReportLab (rules 1, 12, 17, 19, 24)."""

import io
from collections.abc import Mapping, Sequence
from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.lib.colors import Color, HexColor
from reportlab.pdfgen.canvas import Canvas
from svglib.svglib import svg2rlg

from app.services.layout import Page
from app.services.render.compose import (
    EllipseOp,
    ImageOp,
    Op,
    QrOp,
    RectOp,
    TextRun,
    mm_to_pt,
)
from app.services.render.fonts import font_name
from app.services.render.qr import dark_runs, qr_matrix

CUT_LINE_COLOR = HexColor("#9E9E9E")
CUT_LINE_WIDTH_PT = 0.25
CUT_LINE_DASH_PT = (2, 2)


def color(value: str) -> Color:
    return HexColor(value, hasAlpha=len(value) == 9)


class _PdfPainter:
    def __init__(self, page_width_mm: float, page_height_mm: float, title: str) -> None:
        self.buffer = io.BytesIO()
        self.page_height_pt = mm_to_pt(page_height_mm)
        self.canvas = Canvas(
            self.buffer, pagesize=(mm_to_pt(page_width_mm), self.page_height_pt), pageCompression=1
        )
        self.canvas.setTitle(title)
        self.canvas.setCreator("Price Tag Generator")
        self._qr_forms: dict[tuple, str] = {}
        self._svgs: dict[Path, object] = {}

    # The canvas origin is moved to the tag's top-left corner, so a tag-local point
    # (x mm, y mm down) is at (x, -y) in points.

    def tag(self, x_mm: float, y_mm: float, width_mm: float, height_mm: float, ops: Sequence[Op]) -> None:
        c = self.canvas
        c.saveState()
        c.translate(mm_to_pt(x_mm), self.page_height_pt - mm_to_pt(y_mm))
        clip = c.beginPath()
        clip.rect(0, -mm_to_pt(height_mm), mm_to_pt(width_mm), mm_to_pt(height_mm))
        c.clipPath(clip, stroke=0, fill=0)  # nothing spills onto a neighbouring tag (rule 17)
        for op in ops:
            self._draw(op)
        c.restoreState()

    def cut_lines(self, x_mm: float, y_mm: float, width_mm: float, height_mm: float) -> None:
        """Dashed guides on the tag edges; they change neither size nor spacing (rule 19)."""
        c = self.canvas
        c.saveState()
        c.setStrokeColor(CUT_LINE_COLOR)
        c.setLineWidth(CUT_LINE_WIDTH_PT)
        c.setDash(*CUT_LINE_DASH_PT)
        c.rect(
            mm_to_pt(x_mm), self.page_height_pt - mm_to_pt(y_mm + height_mm),
            mm_to_pt(width_mm), mm_to_pt(height_mm), stroke=1, fill=0,
        )
        c.restoreState()

    def next_page(self) -> None:
        self.canvas.showPage()

    def finish(self) -> bytes:
        self.canvas.save()
        return self.buffer.getvalue()

    # --- operations -----------------------------------------------------------------------

    def _draw(self, op: Op) -> None:
        if isinstance(op, TextRun):
            self._text(op)
        elif isinstance(op, RectOp):
            self._shape(op, ellipse=False)
        elif isinstance(op, EllipseOp):
            self._shape(op, ellipse=True)
        elif isinstance(op, ImageOp):
            self._image(op)
        elif isinstance(op, QrOp):
            self._qr(op)

    def _text(self, op: TextRun) -> None:
        c = self.canvas
        c.setFont(font_name(op.bold), op.font_size_pt)
        c.setFillColor(color(op.color))
        c.drawString(mm_to_pt(op.x_mm), -mm_to_pt(op.baseline_mm), op.text)

    def _shape(self, op: RectOp | EllipseOp, *, ellipse: bool) -> None:
        c = self.canvas
        c.saveState()
        if op.fill:
            c.setFillColor(color(op.fill))
        if op.stroke:
            c.setStrokeColor(color(op.stroke))
            c.setLineWidth(op.stroke_width_pt)
            if op.dash_pt:
                c.setDash(list(op.dash_pt))
        x, y = mm_to_pt(op.x_mm), -mm_to_pt(op.y_mm + op.height_mm)
        w, h = mm_to_pt(op.width_mm), mm_to_pt(op.height_mm)
        stroke, fill = int(op.stroke is not None), int(op.fill is not None)
        if ellipse:
            c.ellipse(x, y, x + w, y + h, stroke=stroke, fill=fill)
        elif isinstance(op, RectOp) and op.corner_radius_mm > 0:
            radius = min(mm_to_pt(op.corner_radius_mm), w / 2, h / 2)
            c.roundRect(x, y, w, h, radius, stroke=stroke, fill=fill)
        else:
            c.rect(x, y, w, h, stroke=stroke, fill=fill)
        c.restoreState()

    def _image(self, op: ImageOp) -> None:
        c = self.canvas
        x, y = mm_to_pt(op.x_mm), -mm_to_pt(op.y_mm + op.height_mm)
        w, h = mm_to_pt(op.width_mm), mm_to_pt(op.height_mm)
        if op.path.suffix.lower() == ".svg":
            drawing = self._svgs.get(op.path)
            if drawing is None:
                drawing = self._svgs[op.path] = svg2rlg(str(op.path))
            if drawing is None or not drawing.width or not drawing.height:
                raise ValueError(f"cannot read SVG {op.path.name}")
            sx, sy = w / drawing.width, h / drawing.height
            if op.fit == "contain":
                sx = sy = min(sx, sy)
            c.saveState()
            c.translate(x + (w - drawing.width * sx) / 2, y + (h - drawing.height * sy) / 2)
            c.scale(sx, sy)
            renderPDF.draw(drawing, c, 0, 0)
            c.restoreState()
        else:
            c.drawImage(
                str(op.path), x, y, w, h,
                preserveAspectRatio=op.fit == "contain", anchor="c", mask="auto",
            )

    def _qr(self, op: QrOp) -> None:
        """Vector squares. Identical codes are drawn once as a form and reused (rule 24)."""
        key = (op.data, op.error_correction, op.quiet_zone_modules, op.size_mm, op.color, op.background)
        name = self._qr_forms.get(key)
        if name is None:
            name = self._qr_forms[key] = f"qr{len(self._qr_forms)}"
            self._make_qr_form(name, op)
        c = self.canvas
        c.saveState()
        c.translate(mm_to_pt(op.x_mm), -mm_to_pt(op.y_mm + op.size_mm))
        c.doForm(name)
        c.restoreState()

    def _make_qr_form(self, name: str, op: QrOp) -> None:
        c = self.canvas
        matrix = qr_matrix(op.data, op.error_correction)
        size = mm_to_pt(op.size_mm)
        modules = len(matrix) + 2 * op.quiet_zone_modules  # quiet zone lies inside the size (rule 20)
        module = size / modules
        c.beginForm(name, lowerx=0, lowery=0, upperx=size, uppery=size)
        if op.background:
            c.setFillColor(color(op.background))
            c.rect(0, 0, size, size, stroke=0, fill=1)
        c.setFillColor(color(op.color))
        path = c.beginPath()
        for row_index, row in enumerate(matrix):
            y = size - (op.quiet_zone_modules + row_index + 1) * module
            for start, length in dark_runs(row):
                path.rect((op.quiet_zone_modules + start) * module, y, length * module, module)
        c.drawPath(path, stroke=0, fill=1)
        c.endForm()


def render_pdf(
    pages: Sequence[Page[str]],
    composed: Mapping[str, Sequence[Op]],
    *,
    tag_width_mm: float,
    tag_height_mm: float,
    page_width_mm: float,
    page_height_mm: float,
    cut_lines: bool,
    title: str,
) -> bytes:
    """`pages` hold product ids; `composed` maps each id to its drawing operations."""
    painter = _PdfPainter(page_width_mm, page_height_mm, title)
    for number, page in enumerate(pages):
        if number:
            painter.next_page()
        for slot in page.slots:
            painter.tag(slot.x_mm, slot.y_mm, tag_width_mm, tag_height_mm, composed[slot.item])
        if cut_lines:
            for slot in page.slots:
                painter.cut_lines(slot.x_mm, slot.y_mm, tag_width_mm, tag_height_mm)
    return painter.finish()
