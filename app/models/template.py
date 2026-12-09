"""Price tag template schema (rule 5).

Geometry is in the template's `unit` (mm or cm), measured from the tag's top-left corner
with y pointing down (rule 3). Font sizes and stroke widths are in points (rule 21).

This module checks structure and per-field constraints. Checks that need the whole
template or the filesystem (tag bounds, filename, assets) live in
`app.services.template_validation`.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.formatting import FORMATTERS
from app.models.product import PRODUCT_FIELDS
from app.models.types import (
    Color,
    Length,
    NonNegativeLength,
    NonNegativePoints,
    PositiveLength,
    PositivePoints,
    StrictPositiveInt,
)

SCHEMA_VERSION = 1

# --- Template IDs (rule 22) -------------------------------------------------------------

TEMPLATE_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")
TEMPLATE_ID_MAX_LENGTH = 64
WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(10)}
    | {f"lpt{i}" for i in range(10)}
)


def check_template_id(value: str) -> str:
    if not TEMPLATE_ID_PATTERN.fullmatch(value):
        raise ValueError(
            "must contain only lowercase letters, digits and hyphens, "
            "and start with a letter or digit"
        )
    if len(value) > TEMPLATE_ID_MAX_LENGTH:
        raise ValueError(f"must be at most {TEMPLATE_ID_MAX_LENGTH} characters long")
    if value in WINDOWS_RESERVED_NAMES:
        raise ValueError(f"'{value}' is a reserved Windows device name")
    return value


def is_valid_template_id(value: str) -> bool:
    try:
        check_template_id(value)
    except ValueError:
        return False
    return True


TemplateId = Annotated[str, Field(strict=True), AfterValidator(check_template_id)]

# --- Text content: fixed text + product fields with explicit formatters (rule 4) ---------

FormatterName = Literal["thousands"]

_KIND = {int: "number", str: "text"}


class TextSegment(BaseModel):
    """Fixed text, e.g. " ₸/month"."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(strict=True, min_length=1)]


class FieldSegment(BaseModel):
    """A product value, e.g. {"field": "installment.monthly_payment", "format": "thousands"}."""

    model_config = ConfigDict(extra="forbid")

    field: Annotated[str, Field(strict=True)]
    format: FormatterName | None = None

    @field_validator("field")
    @classmethod
    def _known_field(cls, value: str) -> str:
        if value not in PRODUCT_FIELDS:
            known = ", ".join(sorted(PRODUCT_FIELDS))
            raise ValueError(f"unknown product field '{value}'; known fields: {known}")
        return value

    @field_validator("format")
    @classmethod
    def _formatter_fits_field(cls, value: str | None, info: ValidationInfo) -> str | None:
        field = info.data.get("field")
        if value is None or field is None:
            return value
        expected = FORMATTERS[value].applies_to
        if PRODUCT_FIELDS[field] is not expected:
            raise ValueError(
                f"formatter '{value}' needs a {_KIND[expected]} field, "
                f"but '{field}' is a {_KIND[PRODUCT_FIELDS[field]]} field"
            )
        return value


def _segment_kind(value: Any) -> str:
    if isinstance(value, dict):
        return "field" if "field" in value else "text"
    return "field" if isinstance(value, FieldSegment) else "text"


Segment = Annotated[
    Union[Annotated[TextSegment, Tag("text")], Annotated[FieldSegment, Tag("field")]],
    Discriminator(_segment_kind),
]

HAlign = Literal["left", "center", "right"]
VAlign = Literal["top", "center", "bottom"]


class TextStyle(BaseModel):
    """Text properties shared by positioned text and text inside a stack.

    Field order matters: validators of later fields read earlier ones from `info.data`.
    """

    model_config = ConfigDict(extra="forbid")

    overflow: Literal["single_line", "wrap"] = "single_line"
    max_lines: StrictPositiveInt | None = None
    font_size_pt: PositivePoints
    min_font_size_pt: PositivePoints | None = None
    bold: Annotated[bool, Field(strict=True)] = False
    color: Color = "#000000"
    align: HAlign = "left"
    line_height: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] = 1.2
    content: Annotated[list[Segment], Field(min_length=1)]

    @field_validator("max_lines")
    @classmethod
    def _max_lines_needs_wrap(cls, value: int | None, info: ValidationInfo) -> int | None:
        if value is not None and value > 1 and info.data.get("overflow") == "single_line":
            raise ValueError('max_lines above 1 requires overflow "wrap"')
        return value

    @field_validator("min_font_size_pt")
    @classmethod
    def _min_not_above_size(cls, value: float | None, info: ValidationInfo) -> float | None:
        size = info.data.get("font_size_pt")
        if value is not None and size is not None and value > size:
            raise ValueError(f"must not exceed font_size_pt ({size})")
        return value

    @field_validator("content", mode="before")
    @classmethod
    def _expand_shorthand(cls, value: Any) -> Any:
        # "Без тарифа" -> [{"text": "Без тарифа"}]; strings inside a list become text segments.
        if isinstance(value, str):
            return [{"text": value}]
        if isinstance(value, list):
            return [{"text": item} if isinstance(item, str) else item for item in value]
        return value

    @field_validator("content")
    @classmethod
    def _single_line_has_no_breaks(cls, value: list[Any], info: ValidationInfo) -> list[Any]:
        if info.data.get("overflow") == "single_line":
            for segment in value:
                if isinstance(segment, TextSegment) and ("\n" in segment.text or "\r" in segment.text):
                    raise ValueError('explicit line breaks need overflow "wrap"')
        return value

    def field_paths(self) -> list[str]:
        return [s.field for s in self.content if isinstance(s, FieldSegment)]


class _Box(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: Length
    y: Length
    width: PositiveLength
    height: PositiveLength


# --- Asset references (rule 25: syntax here, existence and containment at load time) -----

ALLOWED_ASSET_SUFFIXES = (".png", ".svg")
MAX_ASSET_PATH_LENGTH = 200


def check_asset_path(value: str) -> str:
    path = PurePosixPath(value)
    if len(value) > MAX_ASSET_PATH_LENGTH:
        raise ValueError(f"must be at most {MAX_ASSET_PATH_LENGTH} characters")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError("must not contain control characters")
    if (
        not value
        or "\\" in value
        or ":" in value
        or path.is_absolute()
        or any(part in ("..", ".") for part in value.split("/"))
    ):
        raise ValueError("must be a relative path inside assets/, using '/' separators")
    if path.suffix.lower() not in ALLOWED_ASSET_SUFFIXES:
        raise ValueError("must be a .png or .svg file")
    return value


AssetPath = Annotated[str, Field(strict=True), AfterValidator(check_asset_path)]
ImageFit = Literal["contain", "fill"]

# --- Elements ---------------------------------------------------------------------------


class TextElement(_Box, TextStyle):
    type: Literal["text"]
    valign: VAlign = "top"


class ImageElement(_Box):
    type: Literal["image"]
    src: AssetPath
    fit: ImageFit = "contain"


class QrElement(BaseModel):
    """Square QR code. `size` includes the quiet zone (rule 20)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["qr"]
    x: Length
    y: Length
    size: PositiveLength
    field: Annotated[str, Field(strict=True)] = "qr_data"
    color: Color = "#000000"
    background: Color | None = "#FFFFFF"
    error_correction: Literal["L", "M", "Q", "H"] = "M"
    quiet_zone_modules: Annotated[int, Field(strict=True, ge=4)] = 4

    @field_validator("field")
    @classmethod
    def _text_field(cls, value: str) -> str:
        if PRODUCT_FIELDS.get(value) is not str:
            text_fields = ", ".join(sorted(k for k, t in PRODUCT_FIELDS.items() if t is str))
            raise ValueError(f"must be a text product field; text fields: {text_fields}")
        return value


class _Shape(_Box):
    fill: Color | None = None
    stroke: Color | None = None
    stroke_width_pt: NonNegativePoints = 0.5
    dash_pt: list[PositivePoints] | None = None

    @model_validator(mode="after")
    def _visible(self) -> "_Shape":
        if self.fill is None and self.stroke is None:
            raise ValueError("set fill, stroke or both; otherwise the shape is invisible")
        return self


class RectElement(_Shape):
    type: Literal["rect"]
    corner_radius: NonNegativeLength = 0


class EllipseElement(_Shape):
    type: Literal["ellipse"]


# --- Horizontal stack (rules 2 and 16) ---------------------------------------------------


class StackText(TextStyle):
    """Text inside a stack. Single-line text takes its measured width; wrapped text needs one."""

    type: Literal["text"]
    width: PositiveLength | None = Field(default=None, validate_default=True)

    @field_validator("width")
    @classmethod
    def _wrap_needs_width(cls, value: float | None, info: ValidationInfo) -> float | None:
        if value is None and info.data.get("overflow") == "wrap":
            raise ValueError('wrapped text inside a stack needs a width')
        return value


class StackImage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["image"]
    src: AssetPath
    width: PositiveLength
    height: PositiveLength
    fit: ImageFit = "contain"


StackChild = Annotated[Union[StackText, StackImage], Field(discriminator="type")]


class StackElement(_Box):
    """Lays children out left to right; the whole group is aligned inside the declared box."""

    type: Literal["stack"]
    align: HAlign = "left"
    valign: VAlign = "center"
    gap: NonNegativeLength = 0
    children: Annotated[list[StackChild], Field(min_length=1)]


Element = Annotated[
    Union[TextElement, ImageElement, QrElement, RectElement, EllipseElement, StackElement],
    Field(discriminator="type"),
]

# Element types that must lie fully inside the tag (rule 17). The rest is decorative
# and is clipped at the tag edge instead.
CONTAINED_ELEMENT_TYPES = frozenset({"text", "qr", "stack"})

# --- Template ---------------------------------------------------------------------------


class TagSize(BaseModel):
    model_config = ConfigDict(extra="forbid")

    width: PositiveLength
    height: PositiveLength


@dataclass(frozen=True)
class FieldUsage:
    """A product field used by a template element, e.g. ('elements[2].children[0]', 'installment.months')."""

    element: str
    field: str


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    id: TemplateId
    name: Annotated[str, Field(strict=True)] | None = None
    description: Annotated[str, Field(strict=True)] | None = None
    unit: Literal["mm", "cm"]
    size: TagSize
    elements: Annotated[list[Element], Field(min_length=1)]

    def field_usages(self) -> Iterator[FieldUsage]:
        """Every product field this template reads, with the element that reads it."""
        for i, element in enumerate(self.elements):
            where = f"elements[{i}]"
            if isinstance(element, TextElement):
                for path in element.field_paths():
                    yield FieldUsage(where, path)
            elif isinstance(element, QrElement):
                yield FieldUsage(where, element.field)
            elif isinstance(element, StackElement):
                for j, child in enumerate(element.children):
                    if isinstance(child, StackText):
                        for path in child.field_paths():
                            yield FieldUsage(f"{where}.children[{j}]", path)

    def text_styles(self) -> Iterator[tuple[str, TextStyle]]:
        """(element location, text style) for every piece of text, stack children included."""
        for i, element in enumerate(self.elements):
            if isinstance(element, TextElement):
                yield f"elements[{i}]", element
            elif isinstance(element, StackElement):
                for j, child in enumerate(element.children):
                    if isinstance(child, StackText):
                        yield f"elements[{i}].children[{j}]", child

    def asset_references(self) -> Iterator[tuple[str, str]]:
        """(location of the src field, asset path) for every image."""
        for i, element in enumerate(self.elements):
            if isinstance(element, ImageElement):
                yield f"elements[{i}].src", element.src
            elif isinstance(element, StackElement):
                for j, child in enumerate(element.children):
                    if isinstance(child, StackImage):
                        yield f"elements[{i}].children[{j}].src", child.src
