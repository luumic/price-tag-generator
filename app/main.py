from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import auth, health, preview, printing, products, templates, web
from app.auth import make_signer
from app.config import BASE_DIR, Settings
from app.services.printing import PrintValidationError
from app.services.products import ProductCatalogError
from app.services.template_validation import TemplateValidationError
from app.services.templates import (
    FileTemplateStore,
    TemplateAlreadyExistsError,
    TemplateNotFoundError,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Report invalid templates at startup; the valid ones stay printable (rule 18).
        FileTemplateStore(settings.templates_dir, settings.assets_dir).log_unavailable()
        yield

    app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)
    app.state.settings = settings
    app.state.session_signer = make_signer(settings)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(products.router)
    app.include_router(templates.router)
    app.include_router(printing.router)
    app.include_router(preview.router)
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=web.WEB_DIR / "static"), name="static")
    # The bundled Noto Sans, so the editor canvas uses the same typeface as the PDF.
    app.mount("/fonts", StaticFiles(directory=BASE_DIR / "fonts"), name="fonts")
    _register_error_handlers(app)
    return app


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(TemplateValidationError)
    async def _invalid_template(_: Request, exc: TemplateValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": {
                    "message": "template validation failed",
                    "template_id": exc.template_id,
                    "filename": exc.filename,
                    "errors": [asdict(e) for e in exc.errors],
                }
            },
        )

    @app.exception_handler(TemplateNotFoundError)
    async def _template_not_found(_: Request, exc: TemplateNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})

    @app.exception_handler(TemplateAlreadyExistsError)
    async def _template_exists(_: Request, exc: TemplateAlreadyExistsError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(PrintValidationError)
    async def _cannot_print(_: Request, exc: PrintValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": {
                    "message": "the request cannot be printed",
                    "errors": [asdict(issue) for issue in exc.issues],
                }
            },
        )

    @app.exception_handler(ProductCatalogError)
    async def _catalog_error(_: Request, exc: ProductCatalogError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content={"detail": str(exc)})


app = create_app()
