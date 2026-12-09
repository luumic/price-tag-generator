"""Sign-in for the template editor: one configured account and a signed session cookie.

The cookie holds `<username>|<expiry>` and an HMAC-SHA256 signature made with the session
secret, so it cannot be forged or extended without the secret. Only the standard library
is used.
"""

import base64
import hashlib
import hmac
import logging
import secrets
import time
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, Response, status

from app.config import Settings

logger = logging.getLogger(__name__)

SESSION_COOKIE = "ptg_session"
# The documented demo password in .env.example; fine locally, never for a deployment.
DEMO_PASSWORD = "pricetag-demo"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class SessionSigner:
    def __init__(self, secret: str, max_age_seconds: int) -> None:
        self._key = secret.encode("utf-8")
        self.max_age_seconds = max_age_seconds

    def issue(self, username: str, now: float | None = None) -> str:
        expires = int((now if now is not None else time.time()) + self.max_age_seconds)
        payload = base64.urlsafe_b64encode(f"{username}|{expires}".encode()).decode().rstrip("=")
        return f"{payload}.{self._sign(payload)}"

    def verify(self, token: str | None, now: float | None = None) -> str | None:
        """The username if the token is genuine and not expired, else None."""
        if not token or token.count(".") != 1:
            return None
        payload, signature = token.split(".")
        if not hmac.compare_digest(signature, self._sign(payload)):
            return None
        try:
            username, expires = (
                base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode().rsplit("|", 1)
            )
            expired = int(expires) < (now if now is not None else time.time())
        except (ValueError, UnicodeDecodeError):
            return None
        return None if expired else username

    def _sign(self, payload: str) -> str:
        digest = hmac.new(self._key, payload.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def make_signer(settings: Settings) -> SessionSigner:
    if settings.session_secret is not None and settings.session_secret.get_secret_value():
        secret = settings.session_secret.get_secret_value()
    else:
        logger.warning("APP_SESSION_SECRET is not set: using a random key, sessions end on restart")
        secret = secrets.token_urlsafe(32)
    if settings.admin_password is None or not settings.admin_password.get_secret_value():
        logger.warning("APP_ADMIN_PASSWORD is not set: sign-in is disabled, templates are read-only")
    elif settings.admin_password.get_secret_value() == DEMO_PASSWORD:
        logger.warning("APP_ADMIN_PASSWORD is the public demo password: change it before deploying")
    return SessionSigner(secret, settings.session_max_age_seconds)


def check_credentials(settings: Settings, username: str, password: str) -> bool:
    expected = settings.admin_password.get_secret_value() if settings.admin_password else ""
    if not expected:
        return False
    # Compare both values in full, so timing does not reveal which one was wrong.
    user_ok = hmac.compare_digest(username.encode(), settings.admin_username.encode())
    password_ok = hmac.compare_digest(password.encode(), expected.encode())
    return user_ok and password_ok


def current_user(request: Request) -> str | None:
    signer: SessionSigner = request.app.state.session_signer
    return signer.verify(request.cookies.get(SESSION_COOKIE))


def set_session_cookie(response: Response, request: Request, username: str) -> None:
    settings: Settings = request.app.state.settings
    signer: SessionSigner = request.app.state.session_signer
    response.set_cookie(
        SESSION_COOKIE,
        signer.issue(username),
        max_age=signer.max_age_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    settings: Settings = request.app.state.settings
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=settings.cookie_secure, samesite="strict")


def require_user(request: Request) -> str:
    """Dependency for routes that change templates or use the editor."""
    username = current_user(request)
    if username is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in required")
    _check_same_origin(request)
    return username


def _check_same_origin(request: Request) -> None:
    """Refuse cross-site writes. The SameSite cookie already blocks them in browsers;
    this is a second line of defence."""
    if request.method not in _UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "cross-site request refused")


UserDep = Annotated[str, Depends(require_user)]
