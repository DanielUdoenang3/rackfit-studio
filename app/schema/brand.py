from typing import Dict, List, Literal, Optional

from pydantic import Field, field_validator, model_validator

from app.models.brand import CUTS
from app.schema.product import CamelModel, Category, _slug

Cut = Literal["woman", "man", "unisex"]
BodyPart = Literal["chest", "waist", "hip", "shoulder", "inseam"]

assert set(CUTS) == set(Cut.__args__)


def _name(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("Enter the brand's name.")
    return value


class BrandCreate(CamelModel):
    id: str = Field(..., description="Lowercase letters, digits and single dashes, e.g. rackfit")
    name: str = Field(..., max_length=120)

    _id = field_validator("id")(classmethod(lambda cls, v: _slug(v)))
    _clean = field_validator("name")(classmethod(lambda cls, v: _name(v)))


class BrandUpdate(CamelModel):
    name: str = Field(..., max_length=120)

    _clean = field_validator("name")(classmethod(lambda cls, v: _name(v)))


class BodyRange(CamelModel):
    """The body a size is made for, in cm."""

    min: float = Field(..., gt=0, le=250)
    max: float = Field(..., gt=0, le=250)

    @model_validator(mode="after")
    def _order(self):
        if not self.min < self.max:
            raise ValueError("min must be below max")
        return self


class ChartSize(CamelModel):
    label: str = Field(..., min_length=1, max_length=32)
    body: Dict[BodyPart, BodyRange] = Field(default_factory=dict)
    foot_length_mm: Optional[float] = Field(None, ge=150, le=350)
    foot_width_mm: Optional[float] = Field(None, ge=60, le=140)

    @field_validator("label")
    @classmethod
    def _label(cls, v):
        if not v.strip():
            raise ValueError("Every size needs a label.")
        return v.strip()


class ChartInput(CamelModel):
    """The whole chart of one category and cut, small to large. An empty list removes it."""

    category: Category
    cut: Cut
    sizes: List[ChartSize] = Field(..., max_length=60)

    @model_validator(mode="after")
    def _rules(self):
        labels = [s.label for s in self.sizes]
        if len(set(labels)) != len(labels):
            raise ValueError("the same size label appears twice")
        if self.category != "shoes" and any(s.foot_length_mm is not None or s.foot_width_mm is not None for s in self.sizes):
            raise ValueError("only shoes have a foot length or width")
        return self
