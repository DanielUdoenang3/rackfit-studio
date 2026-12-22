from typing import Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


def _password_rules(value: str) -> str:
    if len(value) < 10:
        raise ValueError("Password must be at least 10 characters.")
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 bytes.")
    return value


class LoginAdmin(BaseModel):
    email: EmailStr
    password: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class CreateAdmin(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=60)
    last_name: str = Field(..., min_length=1, max_length=60)
    email: EmailStr
    password: str
    is_super_admin: bool = False

    _check_password = field_validator("password")(classmethod(lambda cls, v: _password_rules(v)))


class UpdateAdminProfile(BaseModel):
    first_name: Optional[str] = Field(None, min_length=1, max_length=60)
    last_name: Optional[str] = Field(None, min_length=1, max_length=60)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_new_password: str

    _check_password = field_validator("new_password")(classmethod(lambda cls, v: _password_rules(v)))
