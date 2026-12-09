"""Text fitting (rule 15): wrapping, shrinking to min_font_size_pt, never truncating."""

from dataclasses import dataclass
from typing import Literal

from app.services.render.fonts import string_width_pt

SIZE_STEP_PT = 0.25
_EPSILON_PT = 1e-6


@dataclass(frozen=True)
class FittedText:
    lines: tuple[str, ...]
    font_size_pt: float
    line_widths_pt: tuple[float, ...]
    line_height_pt: float

    @property
    def width_pt(self) -> float:
        return max(self.line_widths_pt, default=0.0)

    @property
    def height_pt(self) -> float:
        return len(self.lines) * self.line_height_pt


def candidate_sizes(font_size_pt: float, min_font_size_pt: float | None) -> list[float]:
    """Font sizes to try, largest first: font_size_pt, then smaller in 0.25 pt steps, ending at the minimum."""
    minimum = font_size_pt if min_font_size_pt is None else min_font_size_pt
    sizes: list[float] = []
    size = font_size_pt
    while size > minimum + _EPSILON_PT:
        sizes.append(size)
        size -= SIZE_STEP_PT
    sizes.append(minimum)
    return sizes


def wrap_words(text: str, bold: bool, size_pt: float, max_width_pt: float) -> list[str] | None:
    """Greedy word wrap that keeps explicit line breaks. None if a single word is too wide.

    Only regular spaces break lines; a no-break space (as in '69 166') keeps words together.
    """
    lines: list[str] = []
    limit = max_width_pt + _EPSILON_PT
    for paragraph in text.splitlines() or [""]:
        words = [w for w in paragraph.split(" ") if w]
        if not words:
            lines.append("")
            continue
        current = words[0]
        if string_width_pt(current, bold, size_pt) > limit:
            return None
        for word in words[1:]:
            candidate = f"{current} {word}"
            if string_width_pt(candidate, bold, size_pt) <= limit:
                current = candidate
            elif string_width_pt(word, bold, size_pt) > limit:
                return None
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def fit_text(
    text: str,
    *,
    bold: bool,
    font_size_pt: float,
    min_font_size_pt: float | None,
    overflow: Literal["single_line", "wrap"],
    max_lines: int | None,
    line_height: float,
    max_width_pt: float | None,
    max_height_pt: float,
) -> FittedText | None:
    """Largest font size at which the text fits the box, or None if it cannot fit at all.

    `max_width_pt=None` means "no width limit" (single-line text inside a stack, where
    the stack decides the width).
    """
    for size in candidate_sizes(font_size_pt, min_font_size_pt):
        if overflow == "single_line":
            lines = [text]
        else:
            if max_width_pt is None:
                raise ValueError("wrapped text needs a width")
            wrapped = wrap_words(text, bold, size, max_width_pt)
            if wrapped is None:
                continue
            lines = wrapped
            if max_lines is not None and len(lines) > max_lines:
                continue
        widths = tuple(string_width_pt(line, bold, size) for line in lines)
        if max_width_pt is not None and max(widths) > max_width_pt + _EPSILON_PT:
            continue
        line_height_pt = size * line_height
        if len(lines) * line_height_pt > max_height_pt + _EPSILON_PT:
            continue
        return FittedText(tuple(lines), size, widths, line_height_pt)
    return None
