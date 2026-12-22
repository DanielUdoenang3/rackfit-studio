"""
Test setup.

Needs a PostgreSQL database for tests (it is wiped). Set TEST_DATABASE_URL, e.g.

    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/rackfit_test pytest

Redis is replaced by fakeredis; Clothsy and Cloudinary are mocked, so no real call is made.
"""
import os

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/rackfit_test"
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdefghijklmnop")
os.environ.setdefault("SESSION_SECRET", "test-session-secret-0123456789abcdefghij")
os.environ["REDIS_URL"] = ""
os.environ["RUN_WORKER"] = "false"
os.environ["PUBLIC_ORIGINS"] = "http://localhost:3000"
os.environ["PHOTO_PROVIDER"] = "simulated"
os.environ["CLOTHSY_API_KEY"] = ""

from io import BytesIO  # noqa: E402

import fakeredis  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.main import app  # noqa: E402
from app.models.product import Product, ProductColourway  # noqa: E402
from app.services.providers import clothsy as clothsy_module  # noqa: E402
from app.services.providers import set_provider  # noqa: E402
from app.services.providers.clothsy import ClothsyProvider  # noqa: E402
from app.utils.cache import PostgresCache, RedisCache, set_cache  # noqa: E402
from app.utils.database import Base, SessionLocal, engine  # noqa: E402
from app.utils.settings import settings  # noqa: E402

ORIGIN = {"Origin": "http://localhost:3000"}
CLOTHSY = "https://api.clothsyai.fabricvton.com/api/v1"
GARMENT_URL = "https://res.cloudinary.com/demo/image/upload/v1/rackfit/garments/halo-bomber.lilac.png"


@pytest.fixture(scope="session", autouse=True)
def schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def clean_tables(schema):
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE try_ons, credit_events, cache_entries, product_colourways, products, admins"))
    yield


@pytest.fixture(params=["redis", "postgres"])
def cache(request):
    """Every test that uses this runs twice: once with Redis, once with the PostgreSQL fallback."""
    if request.param == "redis":
        backend = RedisCache(fakeredis.FakeAsyncRedis())
    else:
        backend = PostgresCache()
    set_cache(backend)
    yield backend
    set_cache(None)


@pytest.fixture
def redis_cache():
    backend = RedisCache(fakeredis.FakeAsyncRedis())
    set_cache(backend)
    yield backend
    set_cache(None)


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def product(db):
    item = Product(slug="halo-bomber", name="Halo Bomber", modes=["rack", "avatar", "photo"], sizes=["S", "M"])
    item.colourways.append(ProductColourway(slug="lilac", label="Lilac", available=True, garment_image_url=GARMENT_URL,
                                            garment_image_public_id="rackfit/garments/halo-bomber.lilac",
                                            garment_image_version="1"))
    item.colourways.append(ProductColourway(slug="black", label="Black", available=False, garment_image_url=GARMENT_URL))
    db.add(item)
    shoe = Product(slug="cloud-runner", name="Cloud Runner", modes=["rack"])
    shoe.colourways.append(ProductColourway(slug="white", label="White", garment_image_url=GARMENT_URL))
    db.add(shoe)
    db.commit()
    return item


@pytest.fixture
def simulated(monkeypatch):
    monkeypatch.setattr(settings, "PHOTO_PROVIDER", "simulated")
    monkeypatch.setattr(settings, "CLOTHSY_API_KEY", "")
    set_provider(None)
    yield


@pytest.fixture
def live(monkeypatch):
    """Live mode against a mocked Clothsy (see the respx fixture)."""
    monkeypatch.setattr(settings, "PHOTO_PROVIDER", "clothsy")
    monkeypatch.setattr(settings, "CLOTHSY_API_KEY", "test-key")
    monkeypatch.setattr(clothsy_module, "RETRY_WAITS", (0.0, 0.0))
    provider = ClothsyProvider("test-key", CLOTHSY)
    set_provider(provider)
    yield provider
    set_provider(None)


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app, client=("203.0.113.7", 1234))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


def make_photo(fmt="JPEG", size=(640, 800), exif=None) -> bytes:
    image = Image.new("RGB", size, (200, 120, 90))
    out = BytesIO()
    if exif is not None:
        image.save(out, fmt, exif=exif)
    else:
        image.save(out, fmt)
    return out.getvalue()


def transparent_png(size=(600, 800)) -> bytes:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste((40, 40, 160, 255), (100, 100, 500, 700))
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def form(key="key-0000000000000001", variant="halo-bomber.lilac", **overrides):
    data = {
        "variant_id": variant,
        "idempotency_key": key,
        "adult": "true",
        "photo_rights": "true",
        "consent_version": "2026-12-15",
    }
    data.update(overrides)
    return data
