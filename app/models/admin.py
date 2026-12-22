from sqlalchemy import Boolean, Column, DateTime, String

from app.models.base_models import BaseModel


class Admin(BaseModel):
    """A person who can sign in to the admin dashboard."""

    __tablename__ = "admins"

    first_name = Column(String, nullable=False)
    last_name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    is_super_admin = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    last_login = Column(DateTime(timezone=True), nullable=True)
