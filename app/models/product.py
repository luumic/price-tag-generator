"""Product catalog model.

Only `id` is required (rule 29). Display fields may be absent, but their types are
validated when present. Whether a field is actually needed is decided per template,
just before printing (rule 27).
"""

import types
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field

from app.models.types import StrictNonNegativeInt, StrictPositiveInt

StrictText = Annotated[str, Field(strict=True)]


class Installment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    monthly_payment: StrictNonNegativeInt | None = None
    months: StrictPositiveInt | None = None


class Tariff(BaseModel):
    model_config = ConfigDict(extra="ignore")

    minutes_to_other_networks: StrictNonNegativeInt | None = None
    internet_gb: StrictNonNegativeInt | None = None


class Product(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Annotated[str, Field(strict=True, min_length=1)]
    name: StrictText | None = None
    currency: StrictText | None = None
    price_without_tariff: StrictNonNegativeInt | None = None
    price_with_tariff: StrictNonNegativeInt | None = None
    installment: Installment | None = None
    tariff: Tariff | None = None
    qr_data: StrictText | None = None

    def get_field(self, path: str) -> Any:
        """Resolve a dotted path such as 'installment.months'. Returns None if any part is absent."""
        value: Any = self
        for part in path.split("."):
            if value is None:
                return None
            value = getattr(value, part)
        return value


def _unwrap(annotation: Any) -> Any:
    """Strip Optional[...] and Annotated[...] to get the underlying type."""
    origin = get_origin(annotation)
    if origin is Annotated:
        return _unwrap(get_args(annotation)[0])
    if origin in (Union, types.UnionType):
        (inner,) = [arg for arg in get_args(annotation) if arg is not type(None)]
        return _unwrap(inner)
    return annotation


def _leaf_fields(model: type[BaseModel], prefix: str = "") -> dict[str, type]:
    fields: dict[str, type] = {}
    for name, info in model.model_fields.items():
        base = _unwrap(info.annotation)
        path = f"{prefix}{name}"
        if isinstance(base, type) and issubclass(base, BaseModel):
            fields.update(_leaf_fields(base, f"{path}."))
        else:
            fields[path] = base
    return fields


# Every field a template may reference, mapped to its Python type.
# Derived from the model, so adding a product field makes it available to templates.
PRODUCT_FIELDS: dict[str, type] = _leaf_fields(Product)
