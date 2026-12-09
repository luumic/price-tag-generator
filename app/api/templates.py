from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, status
from pydantic import BaseModel

from app.auth import UserDep
from app.dependencies import TemplateStoreDep
from app.errors import FieldError
from app.models.template import TagSize, Template

router = APIRouter(prefix="/api/templates", tags=["templates"])


class TemplateSummary(BaseModel):
    id: str
    name: str | None
    description: str | None
    unit: str
    size: TagSize


class UnavailableTemplate(BaseModel):
    filename: str
    template_id: str | None
    errors: list[FieldError]


class TemplateList(BaseModel):
    templates: list[TemplateSummary]
    unavailable: list[UnavailableTemplate]


@router.get("", response_model=TemplateList)
def list_templates(store: TemplateStoreDep) -> TemplateList:
    """Rescans the templates folder on every call (rule 23)."""
    templates: list[TemplateSummary] = []
    unavailable: list[UnavailableTemplate] = []
    for entry in store.scan():
        if entry.template is not None:
            t = entry.template
            templates.append(
                TemplateSummary(id=t.id, name=t.name, description=t.description, unit=t.unit, size=t.size)
            )
        else:
            assert entry.error is not None
            unavailable.append(
                UnavailableTemplate(
                    filename=entry.filename,
                    template_id=entry.error.template_id,
                    errors=entry.error.errors,
                )
            )
    return TemplateList(templates=templates, unavailable=unavailable)


@router.get("/{template_id}", response_model=Template, response_model_exclude_unset=True)
def get_template(template_id: str, store: TemplateStoreDep) -> Template:
    return store.get(template_id)


_WRITE_RESPONSES = {
    401: {"description": "Sign in required"},
    422: {"description": "The template is invalid; every error names its field"},
}


@router.post(
    "",
    response_model=Template,
    response_model_exclude_unset=True,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "A template with this id already exists"}, **_WRITE_RESPONSES},
)
def upload_template(payload: Annotated[Any, Body()], store: TemplateStoreDep, _: UserDep) -> Template:
    """Validates the template and saves it as templates/<id>.json (rule 26). Never replaces one."""
    return store.create(_require_body(payload))


@router.put(
    "/{template_id}",
    response_model=Template,
    response_model_exclude_unset=True,
    responses={404: {"description": "No template with this id"}, **_WRITE_RESPONSES},
)
def update_template(
    template_id: str, payload: Annotated[Any, Body()], store: TemplateStoreDep, _: UserDep
) -> Template:
    """Replaces a saved template with a complete, validated new version. The id cannot change;
    if validation fails the saved template is left as it was."""
    return store.update(template_id, _require_body(payload))


def _require_body(payload: Any) -> Any:
    if payload is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "request body must be a template JSON object")
    return payload
