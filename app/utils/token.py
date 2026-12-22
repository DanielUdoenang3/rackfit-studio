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
