"""Bundled font (rule 10): Noto Sans, SIL Open Font License, embedded in every PDF.

Noto Sans covers Russian, Kazakh (Ә Ғ Қ Ң Ө Ұ Ү Һ І) and the tenge sign ₸. ReportLab embeds
only the glyphs a document uses.
"""

import threading

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from app.config import BASE_DIR

FONTS_DIR = BASE_DIR / "fonts"
REGULAR = "NotoSans"
BOLD = "NotoSans-Bold"
_FILES = {REGULAR: "NotoSans-Regular.ttf", BOLD: "NotoSans-Bold.ttf"}

_lock = threading.Lock()
_fonts: dict[str, TTFont] | None = None


def _registered() -> dict[str, TTFont]:
    """Loads and registers the fonts once, even when the first requests arrive together."""
    global _fonts
    if _fonts is None:
        with _lock:
            if _fonts is None:
                fonts = {name: TTFont(name, str(FONTS_DIR / filename)) for name, filename in _FILES.items()}
                for font in fonts.values():
                    pdfmetrics.registerFont(font)
                _fonts = fonts
    return _fonts


def font_name(bold: bool) -> str:
    _registered()
    return BOLD if bold else REGULAR


def cap_height_em(bold: bool) -> float:
    """Height of capital letters and digits as a fraction of the font size."""
    return _registered()[font_name(bold)].face.capHeight / 1000


def string_width_pt(text: str, bold: bool, size_pt: float) -> float:
    return pdfmetrics.stringWidth(text, font_name(bold), size_pt)


def missing_characters(text: str, bold: bool) -> list[str]:
    """Characters the font cannot draw (they would print as empty boxes). Line breaks are ignored."""
    glyphs = _registered()[font_name(bold)].face.charToGlyph
    return sorted({ch for ch in text if ch not in "\n\r" and ord(ch) not in glyphs})
