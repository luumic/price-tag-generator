"""Sign-in and sign-out for the template editor."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.auth import UserDep, check_credentials, clear_session_cookie, set_session_cookie
from app.dependencies import SettingsDep

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: Annotated[str, Field(strict=True, max_length=200)]
    password: Annotated[str, Field(strict=True, max_length=200)]


class SessionInfo(BaseModel):
    username: str


@router.post("/login", response_model=SessionInfo)
def login(body: LoginRequest, request: Request, response: Response, settings: SettingsDep) -> SessionInfo:
    if not check_credentials(settings, body.username, body.password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong username or password")
    set_session_cookie(response, request, body.username)
    return SessionInfo(username=body.username)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response) -> None:
    clear_session_cookie(response, request)


@router.get("/me", response_model=SessionInfo)
def me(username: UserDep) -> SessionInfo:
    return SessionInfo(username=username)
