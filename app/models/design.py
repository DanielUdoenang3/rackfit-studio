"""Tees designed by shoppers and, once published, shown in the community lookbook."""
from sqlalchemy import (
    CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import deferred, relationship

from app.models.base_models import BaseModel

DESIGN_STATUSES = ("draft", "pending", "published", "hidden")
REPORT_REASONS = ("offensive", "copied", "spam", "other")


class Design(BaseModel):
    __tablename__ = "designs"

    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(80), nullable=False)
    description = Column(String(500), nullable=True)
    status = Column(String(10), nullable=False, default="draft")
    colour_id = Column(String(64), nullable=False)  # The tee's colour, e.g. chalk

    # The designer's own data (Fabric.js state per side), so the owner can go on editing.
    # Can be large, so it is only loaded when asked for.
    artwork = deferred(Column(JSONB(none_as_null=True), nullable=True))

    front_url = Column(String, nullable=True)       # Transparent artwork, printed on the 3D tee
    front_public_id = Column(String, nullable=True)
    back_url = Column(String, nullable=True)
    back_public_id = Column(String, nullable=True)
    preview_url = Column(String, nullable=True)     # The finished tee: lookbook card and photo try-on
    preview_public_id = Column(String, nullable=True)
    preview_version = Column(String, nullable=True)

    likes_count = Column(Integer, nullable=False, default=0)
    try_ons_count = Column(Integer, nullable=False, default=0)
    published_at = Column(DateTime(timezone=True), nullable=True)
    hidden_reason = Column(String(300), nullable=True)

    customer = relationship("Customer")

    __table_args__ = (
        CheckConstraint("status IN ('draft', 'pending', 'published', 'hidden')", name="ck_designs_status"),
        Index("ix_designs_status_published", "status", "published_at"),
    )


class DesignLike(BaseModel):
    __tablename__ = "design_likes"

    design_id = Column(String, ForeignKey("designs.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (UniqueConstraint("customer_id", "design_id", name="uq_design_likes_person"),)


class DesignReport(BaseModel):
    __tablename__ = "design_reports"

    design_id = Column(String, ForeignKey("designs.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id = Column(String, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False)
    reason = Column(String(16), nullable=False)
    note = Column(String(300), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)  # Set when an admin has decided

    __table_args__ = (
        UniqueConstraint("customer_id", "design_id", name="uq_design_reports_person"),
        CheckConstraint("reason IN ('offensive', 'copied', 'spam', 'other')", name="ck_design_reports_reason"),
    )
