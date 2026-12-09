"""QR matrices, generated in memory only (rules 12 and 20)."""

from functools import lru_cache

import qrcode
from qrcode.constants import ERROR_CORRECT_H, ERROR_CORRECT_L, ERROR_CORRECT_M, ERROR_CORRECT_Q
from qrcode.exceptions import DataOverflowError

_LEVELS = {"L": ERROR_CORRECT_L, "M": ERROR_CORRECT_M, "Q": ERROR_CORRECT_Q, "H": ERROR_CORRECT_H}


class QrDataTooLongError(ValueError):
    pass


@lru_cache(maxsize=1024)
def qr_matrix(data: str, error_correction: str) -> tuple[tuple[bool, ...], ...]:
    """Module grid without the quiet zone; the renderer adds the quiet zone inside the declared size."""
    code = qrcode.QRCode(error_correction=_LEVELS[error_correction], border=0, box_size=1)
    code.add_data(data)
    try:
        code.make(fit=True)
    except (DataOverflowError, ValueError):  # the library raises ValueError past version 40
        raise QrDataTooLongError(f"{len(data)} characters is too long for a QR code") from None
    return tuple(tuple(row) for row in code.get_matrix())


def dark_runs(row: tuple[bool, ...]) -> list[tuple[int, int]]:
    """(start, length) of each run of dark modules, so a row is drawn with few rectangles."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, dark in enumerate((*row, False)):
        if dark and start is None:
            start = i
        elif not dark and start is not None:
            runs.append((start, i - start))
            start = None
    return runs
