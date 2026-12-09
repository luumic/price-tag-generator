"""Explicit value formatters that templates can apply to product fields (rule 4)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# A no-break space keeps "69 166" from ever splitting across lines.
NBSP = " "


def format_thousands(value: int) -> str:
    """69166 -> '69 166' (grouped with no-break spaces)."""
    return f"{value:,}".replace(",", NBSP)


@dataclass(frozen=True)
class Formatter:
    applies_to: type
    apply: Callable[[Any], str]


FORMATTERS: dict[str, Formatter] = {
    "thousands": Formatter(applies_to=int, apply=format_thousands),
}


def format_value(value: Any, formatter: str | None) -> str:
    if formatter is None:
        return str(value)
    return FORMATTERS[formatter].apply(value)
