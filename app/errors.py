"""Error types and helpers shared by validation code."""

from dataclasses import dataclass

# Union tags that Pydantic inserts into error locations after a list index.
_UNION_TAGS = frozenset({"text", "image", "qr", "rect", "ellipse", "stack", "field"})


@dataclass(frozen=True)
class FieldError:
    """One problem, tied to the exact field that needs fixing."""

    field: str
    message: str


def location_to_path(loc: tuple[int | str, ...]) -> str:
    """('elements', 2, 'text', 'content', 0, 'field', 'field') -> 'elements[2].content[0].field'."""
    path = ""
    previous: int | str | None = None
    for part in loc:
        if isinstance(part, int):
            path += f"[{part}]"
        elif isinstance(previous, int) and part in _UNION_TAGS:
            pass  # discriminator tag, not a real field
        else:
            path += f".{part}" if path else part
        previous = part
    return path or "(template)"
