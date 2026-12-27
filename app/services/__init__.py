"""
Shared dependencies used by the controllers:

- get_current_admin / get_current_super_admin: admin dashboard authentication (JWT Bearer).
- get_current_customer: the signed-in customer, or 401 SIGN_IN_REQUIRED.
- get_optional_customer: the same, but None when nobody is signed in.
- get_try_on_customer: the same, but answers in the try-on error format (SESSION_REQUIRED).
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
from app.models.customer import Customer
from app.services.customer.cookies import read_access_cookie
from app.utils.custom_response import error_response
from app.utils.database import get_db
from app.utils.failures import Failure
from app.utils.settings import settings
from app.utils.token import decode_access_token, decode_customer_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/admin/auth/token", scheme_name="Admin")
customer_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", scheme_name="Customer", auto_error=False)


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


# ─── Customers ──────────────────────────────────────────────────────────────────

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def _from_our_site(request: Request) -> bool:
    origin = (request.headers.get("origin") or "").rstrip("/")
    return bool(origin) and origin in settings.public_origins


async def get_optional_customer(
    request: Request, bearer: Optional[str] = Depends(customer_scheme), db: Session = Depends(get_db)
) -> Optional[Customer]:
    """
    Accepts "Authorization: Bearer <token>" or the HttpOnly cookie set at sign-in.

    A browser sends cookies by itself, even when another website started the request. So a change
    made with the cookie must also come from one of PUBLIC_ORIGINS. A Bearer token is never sent
    by itself, so it needs no such check.
    """
    token = bearer
    if token is None:
        token = read_access_cookie(request)
        if token and request.method not in SAFE_METHODS and not _from_our_site(request):
            raise Failure("FORBIDDEN")
    payload = decode_customer_token(token, "access") if token else None
    if payload is None:
        return None
    customer = db.get(Customer, payload["sub"])
    if customer is None or customer.token_version != payload["ver"] or not customer.email_verified:
        return None
    return customer


async def get_current_customer(customer: Optional[Customer] = Depends(get_optional_customer)) -> Customer:
    if customer is None:
        error_response(
            status_code=status.HTTP_401_UNAUTHORIZED, message="Sign in to continue.", data={"code": "SIGN_IN_REQUIRED"}
        )
    return customer


async def get_try_on_customer(customer: Optional[Customer] = Depends(get_optional_customer)) -> Customer:
    if customer is None:
        raise Failure("SESSION_REQUIRED")
    return customer


async def require_same_origin(request: Request) -> None:
    """
    Rule 5. Compares Origin with the fixed list of public addresses, never with Host
    (Host is this service's own address once Next.js forwards the request).
    A missing Origin is refused too.
    """
    if not _from_our_site(request):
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
