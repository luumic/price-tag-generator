"""Shared constrained types. Strict mode rejects strings and booleans where numbers are expected."""

from typing import Annotated

from pydantic import Field

StrictNonNegativeInt = Annotated[int, Field(strict=True, ge=0)]
StrictPositiveInt = Annotated[int, Field(strict=True, gt=0)]

# Lengths are in the template's unit (mm or cm); JSON integers are accepted.
Length = Annotated[float, Field(strict=True, allow_inf_nan=False)]
PositiveLength = Annotated[float, Field(strict=True, allow_inf_nan=False, gt=0)]
NonNegativeLength = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0)]

# Typographic sizes are in points.
PositivePoints = Annotated[float, Field(strict=True, allow_inf_nan=False, gt=0)]
NonNegativePoints = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0)]

Color = Annotated[
    str,
    Field(
        strict=True,
        pattern=r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$",
        description="Hex colour: #RRGGBB or #RRGGBBAA",
    ),
]
