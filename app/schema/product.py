import re
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

from app.models.product import PRODUCT_MODES

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _slug(value: Optional[str]) -> Optional[str]:
    if value is None:
        return value
    value = value.strip().lower()
    if not SLUG.fullmatch(value) or len(value) > 64:
        raise ValueError("Use lowercase letters, digits and single dashes, e.g. halo-bomber (max 64).")
    return value


def _modes(value: Optional[List[str]]) -> Optional[List[str]]:
    if value is None:
        return value
    cleaned = []
    for mode in value:
        if mode not in PRODUCT_MODES:
            raise ValueError(f"Unknown mode '{mode}'. Allowed: {', '.join(PRODUCT_MODES)}.")
        if mode not in cleaned:
            cleaned.append(mode)
    return cleaned


def _hex(value: Optional[str]) -> Optional[str]:
    if value is None:
        return value
    if not HEX.fullmatch(value):
        raise ValueError("Use a colour like #B9A3E3.")
    return value.upper()


class ColourwayCreate(BaseModel):
    id: str = Field(..., description="Colour slug, e.g. lilac. Joined to the product id it makes the variant id.")
    label: str = Field(..., min_length=1, max_length=64, description="Shown to shoppers, e.g. Lilac")
    hex_code: Optional[str] = Field(None, description="Swatch colour, e.g. #B9A3E3")
    available: bool = True
    sort_order: int = 0

    _check_id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))
    _check_hex = field_validator("hex_code")(classmethod(lambda cls, v: _hex(v)))


class ColourwayUpdate(BaseModel):
    id: Optional[str] = None
    label: Optional[str] = Field(None, min_length=1, max_length=64)
    hex_code: Optional[str] = None
    available: Optional[bool] = None
    sort_order: Optional[int] = None

    _check_id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))
    _check_hex = field_validator("hex_code")(classmethod(lambda cls, v: _hex(v)))


class ProductCreate(BaseModel):
    id: str = Field(..., description="Product slug, e.g. halo-bomber")
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = None
    category: Optional[str] = Field(None, max_length=64)
    price: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2)
    currency: str = Field("NGN", min_length=3, max_length=3)
    sizes: List[str] = Field(default_factory=list)
    modes: List[str] = Field(default_factory=lambda: ["rack", "avatar", "photo"])
    is_active: bool = True
    sort_order: int = 0
    colourways: List[ColourwayCreate] = Field(default_factory=list)

    _check_id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))
    _check_modes = field_validator("modes")(classmethod(lambda cls, v: _modes(v)))
    _check_currency = field_validator("currency")(classmethod(lambda cls, v: v.upper()))


class ProductUpdate(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    description: Optional[str] = None
    category: Optional[str] = Field(None, max_length=64)
    price: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)
    sizes: Optional[List[str]] = None
    modes: Optional[List[str]] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None

    _check_id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))
    _check_modes = field_validator("modes")(classmethod(lambda cls, v: _modes(v)))
    _check_currency = field_validator("currency")(classmethod(lambda cls, v: v.upper() if v else v))
