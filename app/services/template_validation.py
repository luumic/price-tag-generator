"""Template validation shared by folder discovery and uploads (rules 10, 14, 17, 22, 25, 26)."""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image
from pydantic import ValidationError
from svglib.svglib import svg2rlg

from app.errors import FieldError, location_to_path
from app.models.template import (
    CONTAINED_ELEMENT_TYPES,
    QrElement,
    Template,
    TextSegment,
    is_valid_template_id,
)
from app.services.render.fonts import missing_characters

# Floating-point slack for bounds checks, in template units.
_EPSILON = 1e-9


@dataclass(eq=False)
class TemplateValidationError(Exception):
    template_id: str | None
    errors: list[FieldError]
    filename: str | None = None

    def __str__(self) -> str:
        name = self.template_id or self.filename or "<unknown>"
        details = "; ".join(f"{e.field}: {e.message}" for e in self.errors)
        return f"template '{name}' is invalid: {details}"


@dataclass
class _Collector:
    errors: list[FieldError] = field(default_factory=list)

    def add(self, location: str, message: str) -> None:
        self.errors.append(FieldError(location, message))


def _pydantic_errors(exc: ValidationError) -> list[FieldError]:
    return [
        FieldError(location_to_path(e["loc"]), e["msg"].removeprefix("Value error, "))
        for e in exc.errors()
    ]


def _check_bounds(template: Template, out: _Collector) -> None:
    """Text, QR codes and stacks must lie fully inside the tag (rule 17)."""
    tag_w, tag_h = template.size.width, template.size.height
    unit = template.unit
    for i, element in enumerate(template.elements):
        if element.type not in CONTAINED_ELEMENT_TYPES:
            continue
        if isinstance(element, QrElement):
            width = height = element.size
            size_fields = ("size", "size")
        else:
            width, height = element.width, element.height
            size_fields = ("width", "height")
        where = f"elements[{i}]"
        what = "the QR code including its quiet zone" if element.type == "qr" else element.type
        if element.x < -_EPSILON:
            out.add(f"{where}.x", f"{what} starts left of the tag (x={element.x} {unit})")
        if element.y < -_EPSILON:
            out.add(f"{where}.y", f"{what} starts above the tag (y={element.y} {unit})")
        if element.x + width > tag_w + _EPSILON:
            out.add(
                f"{where}.{size_fields[0]}",
                f"{what} ends at x={element.x + width:g} {unit}, past the tag width of {tag_w:g} {unit}",
            )
        if element.y + height > tag_h + _EPSILON:
            out.add(
                f"{where}.{size_fields[1]}",
                f"{what} ends at y={element.y + height:g} {unit}, past the tag height of {tag_h:g} {unit}",
            )


def _check_assets(template: Template, assets_dir: Path, out: _Collector) -> None:
    """Assets must resolve, symlinks included, to a readable image inside assets/ (rule 25)."""
    root = assets_dir.resolve()
    for location, src in template.asset_references():
        try:
            target = (root / src).resolve()
            if not target.is_relative_to(root):
                out.add(location, f"'{src}' resolves outside the assets folder")
            elif not target.is_file():
                out.add(location, f"asset not found: assets/{src}")
            else:
                stat = target.stat()
                problem = _unreadable_image(target, stat.st_mtime_ns, stat.st_size)
                if problem:
                    out.add(location, f"assets/{src} {problem}")
        except (OSError, ValueError):
            # e.g. a path component longer than the filesystem allows.
            out.add(location, f"assets/{src} cannot be opened")


@lru_cache(maxsize=256)
def _unreadable_image(path: Path, mtime_ns: int, size: int) -> str | None:
    """Why the renderer could not draw this file, or None. Cached per file version,
    because templates are rescanned on every request."""
    if path.suffix.lower() == ".svg":
        drawing = svg2rlg(str(path))
        if drawing is None or not drawing.width or not drawing.height:
            return "is not a valid SVG image with a width and height"
        return None
    try:
        with Image.open(path) as image:
            if image.format != "PNG":
                return f"is not a PNG file (found {image.format or 'unknown format'})"
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return "is not a valid PNG image"
    return None


def _check_glyphs(template: Template, out: _Collector) -> None:
    """Fixed text must be drawable with the bundled font (rule 10). Product values are
    checked before printing, because they are only known then."""
    for location, style in template.text_styles():
        fixed = "".join(s.text for s in style.content if isinstance(s, TextSegment))
        missing = missing_characters(fixed, style.bold)
        if missing:
            weight = "bold" if style.bold else "regular"
            listed = ", ".join(f"'{ch}' (U+{ord(ch):04X})" for ch in missing)
            out.add(f"{location}.content", f"the {weight} font has no glyph for {listed}")


def _template_id_of(data: Any) -> str | None:
    if isinstance(data, dict) and isinstance(data.get("id"), str):
        return data["id"]
    return None


def validate_template(data: Any, *, assets_dir: Path, filename: str | None = None) -> Template:
    """Validate raw template JSON. `filename` is given for templates discovered in the folder.

    Raises TemplateValidationError with every problem found, each tied to a field.
    """
    template_id = _template_id_of(data)
    if not isinstance(data, dict):
        raise TemplateValidationError(
            template_id, [FieldError("(template)", "a template must be a JSON object")], filename
        )

    try:
        template = Template.model_validate(data)
    except ValidationError as exc:
        errors = _pydantic_errors(exc)
        _check_filename(template_id, filename, errors)
        raise TemplateValidationError(template_id, errors, filename) from None

    out = _Collector()
    _check_filename(template.id, filename, out.errors)
    _check_bounds(template, out)
    _check_assets(template, assets_dir, out)
    _check_glyphs(template, out)
    if out.errors:
        raise TemplateValidationError(template.id, out.errors, filename)
    return template


def _check_filename(template_id: str | None, filename: str | None, errors: list[FieldError]) -> None:
    # An invalid id is already reported on its own; comparing it to the filename adds noise.
    if filename is None or template_id is None or not is_valid_template_id(template_id):
        return
    expected = f"{template_id}.json"
    if filename != expected:
        errors.append(
            FieldError("id", f"must match the filename: '{filename}' declares id '{template_id}', expected file '{expected}'")
        )

