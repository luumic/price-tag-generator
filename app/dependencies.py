from typing import Annotated

from fastapi import Depends, Request

from app.config import Settings
from app.services.products import ProductRepository
from app.services.templates import FileTemplateStore


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_product_repository(settings: SettingsDep) -> ProductRepository:
    return ProductRepository(settings.products_file)


def get_template_store(settings: SettingsDep) -> FileTemplateStore:
    return FileTemplateStore(settings.templates_dir, settings.assets_dir)


ProductRepositoryDep = Annotated[ProductRepository, Depends(get_product_repository)]
TemplateStoreDep = Annotated[FileTemplateStore, Depends(get_template_store)]
