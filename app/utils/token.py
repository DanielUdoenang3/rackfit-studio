from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt

from app.utils.settings import settings

SECRET_KEY = settings.SECRET_KEY
JWT_ALGORITHM = settings.JWT_ALGORITHM
REFRESH_TOKEN_EXPIRES_IN = settings.REFRESH_TOKEN_EXPIRES_IN
ACCESS_TOKEN_EXPIRES_IN = settings.ACCESS_TOKEN_EXPIRES_IN


def _encode(data: dict, token_type: str, lifetime: timedelta) -> str:
    to_encode = data.copy()
    to_encode.update({"exp": datetime.now(timezone.utc) + lifetime, "type": token_type})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=JWT_ALGORITHM)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    return _encode(data, "access", expires_delta or timedelta(seconds=ACCESS_TOKEN_EXPIRES_IN))


def create_refresh_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    return _encode(data, "refresh", expires_delta or timedelta(seconds=REFRESH_TOKEN_EXPIRES_IN))


def _decode(token: str, token_type: str) -> Optional[dict]:
    try:
        decoded = jwt.decode(token, SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except JWTError:  # Covers expired and tampered tokens
        return None
    return decoded if decoded.get("type") == token_type else None


def decode_access_token(token: str) -> Optional[dict]:
    return _decode(token, "access")


def decode_refresh_token(token: str) -> Optional[dict]:
    return _decode(token, "refresh")


def refresh_access_token(token: str) -> Optional[str]:
    decoded = decode_refresh_token(token)
    if decoded:
        return create_access_token(data={"email": decoded["email"]})
    return None


# ─── Customers ──────────────────────────────────────────────────────────────────
# Customer tokens have their own types, so one can never open the admin dashboard, or the reverse.
# "ver" is the customer's token_version: changing the password makes every older token useless.

PASSWORD_RESET_EXPIRES_IN = 600


def create_customer_access_token(customer_id: str, version: int) -> str:
    return _encode({"sub": customer_id, "ver": version}, "customer_access", timedelta(seconds=ACCESS_TOKEN_EXPIRES_IN))


def create_customer_refresh_token(customer_id: str, version: int) -> str:
    return _encode({"sub": customer_id, "ver": version}, "customer_refresh", timedelta(seconds=REFRESH_TOKEN_EXPIRES_IN))


def create_password_reset_token(customer_id: str, version: int) -> str:
    """Works once: the reset it allows raises token_version, which ends the token too."""
    return _encode({"sub": customer_id, "ver": version}, "customer_reset", timedelta(seconds=PASSWORD_RESET_EXPIRES_IN))


def decode_customer_token(token: str, purpose: str) -> Optional[dict]:
    """purpose is access, refresh or reset."""
    payload = _decode(token, f"customer_{purpose}")
    return payload if payload and payload.get("sub") and isinstance(payload.get("ver"), int) else None
