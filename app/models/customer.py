"""Shoppers: their account, emailed codes, saved measurements and saved pieces."""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.models.base_models import BaseModel

OTP_PURPOSES = ("verify_email", "reset_password")


class Customer(BaseModel):
    __tablename__ = "customers"

    name = Column(String(120), nullable=False)
    # Shown to other people beside a published design. Falls back to the first name.
    display_name = Column(String(40), nullable=True)
    email = Column(String(254), unique=True, index=True, nullable=False)  # Always lower case
    phone = Column(String(20), nullable=True)
    hashed_password = Column(String, nullable=False)
    email_verified = Column(Boolean, nullable=False, default=False)
    # Part of every token. Changing the password raises it, which signs out every device.
    token_version = Column(Integer, nullable=False, default=1)
    default_address = Column(JSONB, nullable=True)
    last_login = Column(DateTime(timezone=True), nullable=True)

    @property
    def public_name(self) -> str:
        return self.display_name or (self.name.split() or ["RackFit shopper"])[0]


class CustomerOtp(BaseModel):
    """A six-digit code sent by email. Only a keyed digest is stored, never the code."""

    __tablename__ = "customer_otps"

    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False)
    purpose = Column(String(20), nullable=False)
    code_digest = Column(String(64), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("purpose IN ('verify_email', 'reset_password')", name="ck_customer_otps_purpose"),
        Index("ix_customer_otps_lookup", "customer_id", "purpose"),
    )


class BodyProfile(BaseModel):
    """
    The measurements a shopper chose to save, one set per account. Mirrors the frontend's
    AvatarProfile. Lengths are always centimetres; `unit` is only how to display them.
    """

    __tablename__ = "body_profiles"

    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), unique=True, nullable=False)
    preset = Column(String(8), nullable=False)                  # man | woman
    volume = Column(Numeric(5, 2), nullable=True)               # Body volume slider, 0 to 100
    chest = Column(Numeric(5, 1), nullable=False)
    waist = Column(Numeric(5, 1), nullable=False)
    hip = Column(Numeric(5, 1), nullable=False)
    shoulder = Column(Numeric(5, 1), nullable=False)
    # Null means not given. Older pages do not send these, and saving there leaves them alone.
    height = Column(Numeric(5, 1), nullable=True)               # cm
    inseam = Column(Numeric(5, 1), nullable=True)               # cm
    foot_length = Column(Numeric(5, 1), nullable=True)          # mm
    foot_width = Column(Numeric(5, 1), nullable=True)           # mm
    # Which of these were typed from a tape measure. Only these may be called "your" size.
    measured = Column(JSONB, nullable=False, default=list)
    unit = Column(String(2), nullable=False, default="cm")
    skin_tone = Column(String(8), nullable=False, default="tone-3")

    __table_args__ = (
        CheckConstraint("preset IN ('man', 'woman')", name="ck_body_profiles_preset"),
        CheckConstraint("unit IN ('cm', 'in')", name="ck_body_profiles_unit"),
    )


class SavedItem(BaseModel):
    """A saved piece. One entry per piece and colour: saving another size replaces the size."""

    __tablename__ = "saved_items"

    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    colourway_id = Column(String, ForeignKey("product_colourways.id", ondelete="CASCADE"), nullable=False, index=True)
    size_id = Column(String(64), nullable=False)
    saved_at = Column(DateTime(timezone=True), nullable=False)

    colourway = relationship("ProductColourway")

    __table_args__ = (UniqueConstraint("customer_id", "colourway_id", name="uq_saved_items_piece"),)
