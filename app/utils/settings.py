import json
from pathlib import Path
from typing import List

from decouple import config
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

# Use this to build paths inside the project
BASE_DIR = Path(__file__).resolve().parent.parent


def _list(value: str) -> List[str]:
    """Reads a list from the environment, written either as JSON or comma-separated."""
    value = (value or "").strip()
    if not value:
        return []
    if value.startswith("["):
        return [str(item).strip().rstrip("/") for item in json.loads(value)]
    return [item.strip().rstrip("/") for item in value.split(",") if item.strip()]


LOCAL_ORIGINS = "http://localhost:3000,http://localhost:3210"


class Settings(BaseSettings):
    """Class to hold application's config values."""

    # ── App ────────────────────────────────────────────────────────────────────
    ENVIRONMENT: str = config("ENVIRONMENT", default="development")

    # ── Auth (admin dashboard) ─────────────────────────────────────────────────
    SECRET_KEY: str = config("SECRET_KEY", default="")
    JWT_ALGORITHM: str = config("JWT_ALGORITHM", default="HS256")
    ACCESS_TOKEN_EXPIRES_IN: int = config("ACCESS_TOKEN_EXPIRES_IN", default=3600, cast=int)
    REFRESH_TOKEN_EXPIRES_IN: int = config("REFRESH_TOKEN_EXPIRES_IN", default=604800, cast=int)

    # ── Shopper session cookie ─────────────────────────────────────────────────
    SESSION_SECRET: str = config("SESSION_SECRET", default="")

    # ── Database (PostgreSQL is the main database) ─────────────────────────────
    DATABASE_URL: str = config("DATABASE_URL")

    # ── Redis (optional: speed only — limits, locks and caches) ────────────────
    REDIS_URL: str = config("REDIS_URL", default="")

    # ── Origins ────────────────────────────────────────────────────────────────
    # Every public address of the shop site. POST and DELETE from anywhere else are refused.
    # Comma-separated or a JSON list. Read them through settings.public_origins.
    PUBLIC_ORIGINS: str = config("PUBLIC_ORIGINS", default=LOCAL_ORIGINS)
    # Browser apps that call this API directly (the admin dashboard). Read through settings.cors_origins.
    CORS_ORIGINS: str = config("CORS_ORIGINS", default=LOCAL_ORIGINS)
    # Only true when this service sits behind Next.js / a load balancer that sets X-Forwarded-For.
    TRUST_FORWARDED_FOR: bool = config("TRUST_FORWARDED_FOR", default=True, cast=bool)

    # ── Photo try-on (Clothsy AI) ──────────────────────────────────────────────
    PHOTO_PROVIDER: str = config("PHOTO_PROVIDER", default="clothsy")  # clothsy | simulated
    CLOTHSY_API_KEY: str = config("CLOTHSY_API_KEY", default="")
    CLOTHSY_BASE_URL: str = config("CLOTHSY_BASE_URL", default="https://api.clothsyai.fabricvton.com/api/v1")
    # Clothsy's docs say 60 or 600 status checks a minute. Plan for the lower one.
    CLOTHSY_POLLS_PER_MINUTE: int = config("CLOTHSY_POLLS_PER_MINUTE", default=50, cast=int)

    TRYON_SESSION_DAILY_LIMIT: int = config("TRYON_SESSION_DAILY_LIMIT", default=6, cast=int)
    TRYON_CLIENT_DAILY_LIMIT: int = config("TRYON_CLIENT_DAILY_LIMIT", default=20, cast=int)
    TRYON_GLOBAL_DAILY_LIMIT: int = config("TRYON_GLOBAL_DAILY_LIMIT", default=35, cast=int)
    TRYON_GLOBAL_MINUTE_LIMIT: int = config("TRYON_GLOBAL_MINUTE_LIMIT", default=8, cast=int)

    # Background worker that finishes jobs nobody is watching.
    RUN_WORKER: bool = config("RUN_WORKER", default=True, cast=bool)

    # ── Cloudinary (garment pictures) ──────────────────────────────────────────
    # Format: cloudinary://<api_key>:<api_secret>@<cloud_name>
    CLOUDINARY_URL: str = config("CLOUDINARY_URL", default="")
    CLOUDINARY_FOLDER: str = config("CLOUDINARY_FOLDER", default="rackfit/garments")

    BASE_DIR: str = str(BASE_DIR)

    @field_validator("DATABASE_URL")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        # Render, Heroku and others hand out postgres://, which SQLAlchemy 2 refuses.
        if value.startswith("postgres://"):
            return "postgresql://" + value[len("postgres://"):]
        return value

    @model_validator(mode="after")
    def _check_secrets(self):
        for name in ("SESSION_SECRET", "SECRET_KEY", "CLOTHSY_API_KEY", "CLOUDINARY_URL"):
            if getattr(self, name).lstrip().startswith("#"):
                raise ValueError(f"{name} looks like a comment. In .env, put comments on their own line.")
        if len(self.SESSION_SECRET) < 32:
            raise ValueError("SESSION_SECRET must be set to at least 32 random characters.")
        if len(self.SECRET_KEY) < 32:
            raise ValueError("SECRET_KEY must be set to at least 32 random characters (used to sign admin JWTs).")
        if self.PHOTO_PROVIDER not in ("clothsy", "simulated"):
            raise ValueError("PHOTO_PROVIDER must be 'clothsy' or 'simulated'.")
        return self

    @property
    def public_origins(self) -> List[str]:
        return _list(self.PUBLIC_ORIGINS)

    @property
    def cors_origins(self) -> List[str]:
        return _list(self.CORS_ORIGINS)

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"

    @property
    def photo_mode(self) -> str:
        """live, simulated or off. Only a configured Clothsy key may ever report live."""
        if self.PHOTO_PROVIDER == "simulated":
            return "simulated"
        return "live" if self.CLOTHSY_API_KEY else "off"


settings = Settings()