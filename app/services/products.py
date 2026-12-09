"""Read-only product catalog backed by samples/products.json (rules 7 and 29)."""

import json
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.errors import location_to_path
from app.models.product import Product

_catalog_adapter = TypeAdapter(list[Product])


class ProductCatalogError(Exception):
    """The catalog file is missing, unreadable or invalid."""


class ProductRepository:
    def __init__(self, path: Path) -> None:
        self._path = path

    def list(self) -> list[Product]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise ProductCatalogError(f"cannot read product catalog {self._path.name}: {exc}") from None
        except json.JSONDecodeError as exc:
            raise ProductCatalogError(
                f"product catalog {self._path.name} is not valid JSON "
                f"(line {exc.lineno}, column {exc.colno}): {exc.msg}"
            ) from None
        try:
            products = _catalog_adapter.validate_python(raw)
        except ValidationError as exc:
            details = "; ".join(f"{location_to_path(e['loc'])}: {e['msg']}" for e in exc.errors())
            raise ProductCatalogError(f"product catalog {self._path.name} is invalid: {details}") from None

        seen: set[str] = set()
        duplicates = sorted({p.id for p in products if p.id in seen or seen.add(p.id)})
        if duplicates:
            raise ProductCatalogError(f"duplicate product ids in {self._path.name}: {', '.join(duplicates)}")
        return products

    def get(self, product_id: str) -> Product | None:
        return next((p for p in self.list() if p.id == product_id), None)
