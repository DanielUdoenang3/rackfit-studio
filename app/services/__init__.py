"""
Shared dependencies used by the controllers:

- get_current_admin / get_current_super_admin: admin dashboard authentication (JWT Bearer).
- get_shopper_session: the anonymous, signed shopper session from the cookie (may be None).
- require_shopper_session: the same, but answers 401 SESSION_REQUIRED when there is none.
- require_same_origin: Rule 5, refuses POST/DELETE from anywhere but the shop's own addresses.
- get_client_fingerprint: a one-way fingerprint of the visitor's network address, for limits.
"""
import hashlib
import hmac
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.models.admin import Admin
from app.services.session import read_session_cookie
from app.utils.database import get_db
from app.utils.failures import Failure
from app.utils.settings import settings
from app.utils.token import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/admin/auth/token")


def _credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_admin(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> Admin:
    payload = decode_access_token(token)
    if payload is None or not payload.get("email"):
        raise _credentials_exception()

    admin = db.query(Admin).filter(Admin.email == payload["email"], Admin.is_active.is_(True)).first()
    if admin is None:
        raise _credentials_exception()
    return admin


async def get_current_super_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    if not admin.is_super_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only a super admin can do this.")
    return admin


# ─── Shopper session ────────────────────────────────────────────────────────────

async def get_shopper_session(request: Request) -> Optional[str]:
    """The session id from the signed cookie, or None. Browsing sets no cookie; the first try-on does."""
    return read_session_cookie(request)


async def require_shopper_session(session_id: Optional[str] = Depends(get_shopper_session)) -> str:
    if session_id is None:
        raise Failure("SESSION_REQUIRED")
    return session_id


async def require_same_origin(request: Request) -> None:
    """
    Rule 5. Compares Origin with the fixed list of public addresses, never with Host
    (Host is this service's own address once Next.js forwards the request).
    A missing Origin is refused too.
    """
    origin = (request.headers.get("origin") or "").rstrip("/")
    if not origin or origin not in settings.public_origins:
        raise Failure("FORBIDDEN")


def client_address(request: Request) -> str:
    if settings.TRUST_FORWARDED_FOR:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def get_client_fingerprint(request: Request) -> str:
    """A one-way fingerprint of the address. The address itself is never stored or logged."""
    address = client_address(request)
    digest = hmac.new(settings.SESSION_SECRET.encode(), f"client:{address}".encode(), hashlib.sha256)
    return digest.hexdigest()[:32]
