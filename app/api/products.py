from fastapi import APIRouter, HTTPException, status

from app.dependencies import ProductRepositoryDep
from app.models.product import Product

router = APIRouter(prefix="/api/products", tags=["products"])


@router.get("", response_model=list[Product], response_model_exclude_none=True)
def list_products(repo: ProductRepositoryDep) -> list[Product]:
    return repo.list()


@router.get("/{product_id}", response_model=Product, response_model_exclude_none=True)
def get_product(product_id: str, repo: ProductRepositoryDep) -> Product:
    product = repo.get(product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"product '{product_id}' not found")
    return product
