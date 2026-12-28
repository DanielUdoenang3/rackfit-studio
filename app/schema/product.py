"""
Product schemas: a server-side copy of the frontend's catalogue contract
(src/domain/catalog/schema.ts). Field names are camelCase on the wire, exactly as the frontend's
zod productSchema expects, so the shop can parse API replies with its own schema unchanged.

Keep this file in step with schema.ts. Every rule from its superRefine is enforced here too.
"""
import re
from decimal import Decimal
from typing import Annotated, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.models.product import CATEGORIES, MODES

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
HEX = re.compile(r"^#[0-9a-f]{6}$")

# Must match FIT_POINTS in the frontend's src/domain/measurements.ts.
FIT_POINTS = ("shoulder", "chest", "waist", "hip", "thigh", "inseam")

# "design.<id>" names a shopper's design in photo try-on, so no product may be called "design".
RESERVED_ID = "design"

Category = Literal["tops", "bottoms", "shoes", "accessories"]
Mode = Literal["rack", "avatar", "photo", "fit"]
Finish = Literal[
    "nylon", "canvas", "fleece", "jersey", "poplin", "linen", "twill", "denim",
    "corduroy", "ripstop", "suede", "leather", "mesh", "knit", "acetate",
]
AssetKind = Literal["top", "trousers", "skirt", "shoe", "headwear", "eyewear", "bag"]
Provenance = Literal["measured", "sample-spec", "estimated"]
SizeSystem = Literal["alpha", "EU", "one-size"]
Stretch = Literal["none", "low", "high"]
ToeShape = Literal["round", "almond", "square", "pointed"]
GarmentPoint = Literal[
    "shoulder", "chest", "waist", "hip", "thigh", "inseam", "length", "sleeve", "bicep", "cuff", "hem", "rise",
]
Slip = Annotated[float, Field(gt=0, le=10)]  # Centimetres, more or less
FitPoint = Literal["shoulder", "chest", "waist", "hip", "thigh", "inseam"]

assert set(CATEGORIES) == set(Category.__args__) and set(MODES) == set(Mode.__args__)
assert set(FIT_POINTS) == set(FitPoint.__args__)

# A pleated hem is the widest thing on the rack, at about two and a half metres.
Cm = Field(None, gt=0, le=320)


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


def _slug(value: str) -> str:
    if not isinstance(value, str) or not SLUG.fullmatch(value) or len(value) > 64:
        raise ValueError("use lowercase letters, digits and single dashes, e.g. halo-bomber (max 64)")
    return value


def _hex(value: str) -> str:
    value = value.strip().lower() if isinstance(value, str) else value
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError("use a colour like #b9a3e3")
    return value


# ─── Parts ──────────────────────────────────────────────────────────────────────

class GarmentMeasurements(CamelModel):
    """Finished garment measurements in cm. Circumferences are the full way around. All optional."""

    shoulder: Optional[float] = Cm
    chest: Optional[float] = Cm
    waist: Optional[float] = Cm
    hip: Optional[float] = Cm
    thigh: Optional[float] = Cm
    inseam: Optional[float] = Cm
    length: Optional[float] = Cm        # Highest shoulder point to hem
    sleeve: Optional[float] = Field(None, ge=0, le=120)  # 0 means sleeveless
    bicep: Optional[float] = Cm
    cuff: Optional[float] = Cm
    hem: Optional[float] = Cm
    rise: Optional[float] = Cm          # Crotch to top of waistband, along the front


class SizeSpec(CamelModel):
    id: str
    label: str = Field(..., min_length=1, max_length=32)
    system: SizeSystem
    garment: GarmentMeasurements = Field(default_factory=GarmentMeasurements)
    foot_length_mm: Optional[float] = Field(None, ge=150, le=350)  # Footwear only
    foot_width_mm: Optional[float] = Field(None, ge=60, le=140)    # Shoes only: the foot this size is cut for
    provenance: Provenance
    available: bool = True

    _id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))


class StretchPercent(CamelModel):
    """How far the cloth gives, on top of none, low or high."""

    across: float = Field(..., ge=0, le=200)                 # Around the body
    along: Optional[float] = Field(None, ge=0, le=200)       # Up and down


class EaseBand(CamelModel):
    """Intended ease (garment minus body) at one point, for this product only."""

    min: float
    max: float
    critical: bool

    @model_validator(mode="after")
    def _order(self):
        if not self.min < self.max:
            raise ValueError("ease band min must be below max")
        return self


class Price(CamelModel):
    amount: Decimal = Field(..., ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(..., min_length=3, max_length=3)
    placeholder: bool

    _currency = field_validator("currency")(classmethod(lambda cls, v: v.upper()))


class Asset(CamelModel):
    kind: AssetKind
    finish: Finish
    version: int = Field(..., gt=0)                  # Bump when geometry changes
    covers_foot_cm: float = Field(0, ge=0, le=40)    # Footwear only
    fitted_size_ids: List[str] = Field(default_factory=list)  # Sizes with their own avatar geometry

    _ids = field_validator("fitted_size_ids")(classmethod(lambda cls, v: [_slug(x) for x in v]))


class Rights(CamelModel):
    owner: str = Field(..., min_length=1, max_length=200)
    license: str = Field(..., min_length=1, max_length=200)


class ColourwayCreate(CamelModel):
    id: str
    label: str = Field(..., min_length=1, max_length=64)
    hex: str
    trim_hex: str
    available: bool = True
    sort_order: int = 0
    # Accepted (so the frontend's own catalogue files import as-is) but not stored:
    # `photo` is true exactly when a garment picture is uploaded, and pictures are uploaded files.
    photo: Optional[bool] = None
    picture: Optional[str] = None

    _id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))
    _hex = field_validator("hex", "trim_hex")(classmethod(lambda cls, v: _hex(v)))


class ColourwayUpdate(CamelModel):
    id: Optional[str] = None
    label: Optional[str] = Field(None, min_length=1, max_length=64)
    hex: Optional[str] = None
    trim_hex: Optional[str] = None
    available: Optional[bool] = None
    sort_order: Optional[int] = None

    _id = field_validator("id")(classmethod(lambda cls, v: _slug(v) if v is not None else v))
    _hex = field_validator("hex", "trim_hex")(classmethod(lambda cls, v: _hex(v) if v is not None else v))


# ─── The product ────────────────────────────────────────────────────────────────

class ProductFields(CamelModel):
    """Everything about a product except its colourways."""

    id: str
    name: str = Field(..., min_length=1, max_length=120)
    category: Category
    summary: str = Field(..., min_length=1)
    material: str = Field(..., min_length=1, max_length=200)
    stretch: Optional[Stretch] = None
    # Finer sizing: empty means nobody has said
    tolerance: Optional[Dict[GarmentPoint, Slip]] = None
    stretch_percent: Optional[StretchPercent] = None
    toe_shape: Optional[ToeShape] = None
    brand_id: Optional[str] = Field(None, max_length=64)
    price: Price
    hero: bool = False
    fresh: bool = False
    modes: List[Mode]
    sizes: List[SizeSpec] = Field(..., min_length=1)
    default_size_id: str
    compare_size_ids: Optional[Tuple[str, str]] = None
    ease_bands: Dict[FitPoint, EaseBand] = Field(default_factory=dict)
    asset: Asset
    rights: Rights
    # Backend only
    is_active: bool = True
    sort_order: int = 0

    _id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))

    @field_validator("modes")
    @classmethod
    def _unique_modes(cls, v):
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _rules(self):
        """The superRefine rules of the frontend's productSchema."""
        size_ids = [s.id for s in self.sizes]
        known = set(size_ids)
        problems = []
        if len(known) != len(size_ids):
            problems.append("duplicate size id")
        if self.default_size_id not in known:
            problems.append("defaultSizeId is not one of the sizes")
        for size_id in self.compare_size_ids or ():
            if size_id not in known:
                problems.append(f"unknown compare size {size_id}")
        for size_id in self.asset.fitted_size_ids:
            if size_id not in known:
                problems.append(f"unknown fitted size {size_id}")
        if "fit" in self.modes and not any(b.critical for b in self.ease_bands.values()):
            problems.append("a product that offers fit guidance needs at least one critical ease band")
        if "photo" in self.modes and self.category in ("shoes", "accessories"):
            problems.append("the photo provider documents garments only")
        if self.stretch_percent and self.stretch is None:
            problems.append("stretchPercent also needs stretch: none, low or high")
        if self.category != "shoes" and self.toe_shape:
            problems.append("only shoes have a toeShape")
        if self.category != "shoes" and any(s.foot_width_mm is not None for s in self.sizes):
            problems.append("only shoes have a footWidthMm")
        if self.id == RESERVED_ID:
            problems.append(f"'{RESERVED_ID}' is reserved for shoppers' designs")
        if problems:
            raise ValueError("; ".join(problems))
        return self


class ProductCreate(ProductFields):
    colorways: List[ColourwayCreate] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _unique_colours(self):
        ids = [c.id for c in self.colorways]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate colour id")
        return self


class ProductUpdate(CamelModel):
    """Send only what changes. Colourways have their own endpoints (they own uploaded pictures)."""

    id: Optional[str] = None
    name: Optional[str] = None
    category: Optional[Category] = None
    summary: Optional[str] = None
    material: Optional[str] = None
    stretch: Optional[Stretch] = None
    tolerance: Optional[Dict[GarmentPoint, Slip]] = None
    stretch_percent: Optional[StretchPercent] = None
    toe_shape: Optional[ToeShape] = None
    brand_id: Optional[str] = Field(None, max_length=64)
    price: Optional[Price] = None
    hero: Optional[bool] = None
    fresh: Optional[bool] = None
    modes: Optional[List[Mode]] = None
    sizes: Optional[List[SizeSpec]] = None
    default_size_id: Optional[str] = None
    compare_size_ids: Optional[Tuple[str, str]] = None
    ease_bands: Optional[Dict[FitPoint, EaseBand]] = None
    asset: Optional[Asset] = None
    rights: Optional[Rights] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None


class ProductImport(CamelModel):
    """Bulk load, e.g. the frontend's existing catalogue. All products are checked before any is saved."""

    products: List[ProductCreate] = Field(..., min_length=1, max_length=500)
