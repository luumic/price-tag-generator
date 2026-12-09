"""Print request (rules 9, 19, 28)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.models.types import StrictPositiveInt
from app.services.layout import DEFAULT_GAP_MM, DEFAULT_MARGIN_MM

NonNegativeMm = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


class PrintItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Annotated[str, Field(strict=True, min_length=1)]
    copies: StrictPositiveInt


class PrintRequest(BaseModel):
    """One template, products in print order. Margins and gaps are always millimetres."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "template_id": "installment-tariff",
                    "items": [
                        {"product_id": "samsung-galaxy-s25-fe-128-white", "copies": 2},
                        {"product_id": "apple-iphone-18-pro-max-256-burgundy", "copies": 1},
                        {"product_id": "apple-airpods-5-white", "copies": 1},
                    ],
                    "margin_mm": 10,
                    "gap_x_mm": 0,
                    "gap_y_mm": 0,
                    "cut_lines": True,
                }
            ]
        },
    )

    template_id: Annotated[str, Field(strict=True, min_length=1)]
    items: Annotated[list[PrintItem], Field(min_length=1)]
    margin_mm: NonNegativeMm = DEFAULT_MARGIN_MM
    gap_x_mm: NonNegativeMm = DEFAULT_GAP_MM
    gap_y_mm: NonNegativeMm = DEFAULT_GAP_MM
    cut_lines: Annotated[bool, Field(strict=True)] = True
