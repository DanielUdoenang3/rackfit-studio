"""
The sign-in cookies.

The browser never has to store a token: signing in sets two HttpOnly cookies, which scripts on
the page cannot read. The tokens are also in the reply for apps and tools without cookies.

SameSite is Lax, not Strict, because shoppers come back from Paystack's website after paying and
must still be signed in. Changes made with a cookie are protected by the Origin check instead.
"""
from typing import Optional

from fastapi import Request, Response

from app.utils.settings import settings

REFRESH_PATH = "/api/v1/auth"


def access_cookie_name() -> str:
    # Browsers refuse a __Host- cookie unless it is also Secure, so only use it in production.
    return "__Host-rackfit_access" if settings.is_production else "rackfit_access"


def refresh_cookie_name() -> str:
    return "__Secure-rackfit_refresh" if settings.is_production else "rackfit_refresh"


def _options(path: str) -> dict:
    return {"path": path, "secure": settings.is_production, "httponly": True, "samesite": "lax"}


def set_sign_in_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    response.set_cookie(access_cookie_name(), access_token, max_age=settings.ACCESS_TOKEN_EXPIRES_IN, **_options("/"))
    # Only sent to the auth endpoints, the only ones that use it.
    response.set_cookie(
        refresh_cookie_name(), refresh_token, max_age=settings.REFRESH_TOKEN_EXPIRES_IN, **_options(REFRESH_PATH)
    )


def clear_sign_in_cookies(response: Response) -> None:
    response.delete_cookie(access_cookie_name(), **_options("/"))
    response.delete_cookie(refresh_cookie_name(), **_options(REFRESH_PATH))


def read_access_cookie(request: Request) -> Optional[str]:
    return request.cookies.get(access_cookie_name())


def read_refresh_cookie(request: Request) -> Optional[str]:
    return request.cookies.get(refresh_cookie_name())
