"""Page layout: places tags on A4 pages in a grid (rules 8 and 28).

Pure functions, no PDF. All values are millimetres, measured from the page's top-left
corner with y pointing down, the same convention templates use. The renderer converts
to PDF coordinates.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

A4_WIDTH_MM = 210.0
A4_HEIGHT_MM = 297.0

DEFAULT_MARGIN_MM = 10.0
DEFAULT_GAP_MM = 0.0

MM_PER_UNIT: dict[str, float] = {"mm": 1.0, "cm": 10.0}

# Slack for floating-point comparisons, so a tag that fits exactly is not rejected.
_EPSILON_MM = 1e-6


def to_mm(value: float, unit: Literal["mm", "cm"]) -> float:
    return value * MM_PER_UNIT[unit]


@dataclass(frozen=True)
class PageSpec:
    """Page size and spacing. Margins and gaps are always millimetres (rule 28)."""

    margin_mm: float = DEFAULT_MARGIN_MM
    gap_x_mm: float = DEFAULT_GAP_MM
    gap_y_mm: float = DEFAULT_GAP_MM
    width_mm: float = A4_WIDTH_MM
    height_mm: float = A4_HEIGHT_MM

    def __post_init__(self) -> None:
        for name in ("margin_mm", "gap_x_mm", "gap_y_mm"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a non-negative number, got {value}")

    @property
    def printable_width_mm(self) -> float:
        return self.width_mm - 2 * self.margin_mm

    @property
    def printable_height_mm(self) -> float:
        return self.height_mm - 2 * self.margin_mm


class LayoutError(Exception):
    """A single tag does not fit inside the page margins at its declared size."""


@dataclass(frozen=True)
class Grid:
    columns: int
    rows: int
    tag_width_mm: float
    tag_height_mm: float
    spec: PageSpec

    @property
    def tags_per_page(self) -> int:
        return self.columns * self.rows

    def position(self, index_on_page: int) -> tuple[float, float]:
        """Top-left corner (x, y) of a slot, left to right, then the next row."""
        row, column = divmod(index_on_page, self.columns)
        x = self.spec.margin_mm + column * (self.tag_width_mm + self.spec.gap_x_mm)
        y = self.spec.margin_mm + row * (self.tag_height_mm + self.spec.gap_y_mm)
        return x, y


def compute_grid(tag_width_mm: float, tag_height_mm: float, spec: PageSpec) -> Grid:
    """How many tags fit per row and per column. Raises LayoutError if not even one fits."""
    available_w = spec.printable_width_mm
    available_h = spec.printable_height_mm
    if tag_width_mm > available_w + _EPSILON_MM or tag_height_mm > available_h + _EPSILON_MM:
        raise LayoutError(
            f"a {tag_width_mm:g} × {tag_height_mm:g} mm tag does not fit within the printable area "
            f"of {max(available_w, 0):g} × {max(available_h, 0):g} mm "
            f"({spec.width_mm:g} × {spec.height_mm:g} mm page with {spec.margin_mm:g} mm margins)"
        )
    # n tags need n·w + (n−1)·gap ≤ available, so n ≤ (available + gap) / (w + gap).
    columns = math.floor((available_w + spec.gap_x_mm + _EPSILON_MM) / (tag_width_mm + spec.gap_x_mm))
    rows = math.floor((available_h + spec.gap_y_mm + _EPSILON_MM) / (tag_height_mm + spec.gap_y_mm))
    return Grid(columns, rows, tag_width_mm, tag_height_mm, spec)


@dataclass(frozen=True)
class Slot[T]:
    """One tag on a page: its top-left corner in mm and what to print there."""

    x_mm: float
    y_mm: float
    item: T


@dataclass(frozen=True)
class Page[T]:
    slots: tuple[Slot[T], ...]


def paginate[T](items: Sequence[T], grid: Grid) -> list[Page[T]]:
    """Place items in order: left to right, then the next row, then a new page."""
    per_page = grid.tags_per_page
    pages: list[Page[T]] = []
    for start in range(0, len(items), per_page):
        chunk = items[start : start + per_page]
        slots = tuple(Slot(*grid.position(i), item) for i, item in enumerate(chunk))
        pages.append(Page(slots))
    return pages
