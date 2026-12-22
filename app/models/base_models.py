from uuid_extensions import uuid7
from sqlalchemy import Column, DateTime, String, func

from app.utils.database import Base


class BaseModel(Base):
    """This model creates helper methods for all models"""

    __abstract__ = True
    __allow_unmapped__ = True

    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid7()))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
