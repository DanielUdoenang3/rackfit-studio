from sqlalchemy import BigInteger, Column, DateTime, String, Text

from app.utils.database import Base


class CacheEntry(Base):
    """
    Short-lived values (limits, locks, cached lookups). Only used when REDIS_URL is not set;
    with Redis these live in Redis instead. Expired rows are swept by the worker.
    """

    __tablename__ = "cache_entries"

    key = Column(String(255), primary_key=True)
    value = Column(Text, nullable=True)
    counter = Column(BigInteger, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
