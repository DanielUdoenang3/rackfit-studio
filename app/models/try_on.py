import uuid

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, DateTime, Identity, Index, JSON, SmallInteger, String, Text,
    UniqueConstraint, func, text,
)

from app.utils.database import Base

TRY_ON_STATUSES = ("pending", "ready", "failed")


class TryOn(Base):
    """One photo try-on. Never holds the photo itself (Rule 3)."""

    __tablename__ = "try_ons"

    # A random UUID, because the id is shown to the browser and must not be guessable.
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(64), nullable=False)
    variant_id = Column(String(129), nullable=False, index=True)
    title = Column(String(120), nullable=False)
    consent_version = Column(String(32), nullable=False)
    simulated = Column(Boolean, nullable=False, default=False)

    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    failure_code = Column(String(40), nullable=True)

    # Private: never sent to the browser (Rule 9).
    provider_job_id = Column(String(128), nullable=True)
    result_url = Column(Text, nullable=True)

    # The quota counters this try used, so a failed one can be given back exactly once.
    quota_keys = Column(JSON, nullable=False, default=list)
    refunded = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    last_polled_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("session_id", "idempotency_key", name="uq_try_ons_session_key"),
        CheckConstraint("status IN ('pending', 'ready', 'failed')", name="ck_try_ons_status"),
        Index("ix_try_ons_unfinished", "created_at", postgresql_where=text("status = 'pending'")),
        Index("ix_try_ons_created_at", "created_at"),
    )


class CreditEvent(Base):
    """
    A record of every Clothsy credit spent or returned.
    There is no foreign key on purpose: when a shopper clears their session their jobs are
    deleted, but we still know how many credits were used.
    """

    __tablename__ = "credit_events"

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    try_on_id = Column(String(36), nullable=False, index=True)
    change = Column(SmallInteger, nullable=False)
    reason = Column(String(40), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)

    __table_args__ = (CheckConstraint("change IN (-1, 1)", name="ck_credit_events_change"),)
