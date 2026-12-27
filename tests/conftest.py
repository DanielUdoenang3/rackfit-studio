"""
Test setup.

Needs a PostgreSQL database for tests (it is wiped). Set TEST_DATABASE_URL, e.g.

    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/rackfit_test pytest

Redis is replaced by fakeredis; Clothsy, Cloudinary, Paystack and Resend are mocked, so no
real call is made.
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
os.environ["PAYSTACK_SECRET_KEY"] = "sk_test_0123456789"
os.environ["PAYSTACK_CALLBACK_URL"] = ""
os.environ["FRONTEND_URL"] = "http://localhost:3000"
os.environ["RESEND_API_KEY"] = "re_test"
os.environ["RESEND_EMAIL"] = "hello@rackfit.test"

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
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    yield


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    """Every email that would have been sent. Nothing ever reaches Resend."""
    from app.services import email as mail
    sent = []
    monkeypatch.setattr(mail.resend.Emails, "send", lambda message: sent.append(message) or {"id": "test"})
    monkeypatch.setattr(mail, "RETRY_WAITS", (0.0, 0.0))
    return sent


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


def product_input(product_id="halo-bomber", **overrides) -> dict:
    """A valid product in the frontend's catalogue shape (camelCase), as an admin would send it."""
    data = {
        "id": product_id,
        "name": "Halo Bomber",
        "category": "tops",
        "summary": "Cropped satin bomber with a ribbed hem.",
        "material": "100% recycled nylon, polyester lining",
        "stretch": "none",
        "price": {"amount": 45000, "currency": "NGN", "placeholder": True},
        "hero": True,
        "fresh": False,
        "modes": ["rack", "avatar", "photo", "fit"],
        "colorways": [
            {"id": "lilac", "label": "Lilac", "hex": "#b9a3e3", "trimHex": "#2b2140"},
            {"id": "black", "label": "Black", "hex": "#111111", "trimHex": "#333333", "available": False},
        ],
        "sizes": [
            {"id": "m", "label": "M", "system": "alpha", "provenance": "sample-spec",
             "garment": {"chest": 108, "waist": 100, "length": 62, "sleeve": 61, "shoulder": 46}},
            {"id": "xxl", "label": "XXL", "system": "alpha", "provenance": "sample-spec",
             "garment": {"chest": 132, "waist": 124, "length": 68, "sleeve": 64, "shoulder": 52}},
        ],
        "defaultSizeId": "m",
        "compareSizeIds": ["m", "xxl"],
        "easeBands": {"chest": {"min": 8, "max": 14, "critical": True}, "waist": {"min": 4, "max": 20, "critical": False}},
        "asset": {"kind": "top", "finish": "nylon", "version": 1, "fittedSizeIds": ["m", "xxl"]},
        "rights": {"owner": "RackFit Studio", "license": "Original work"},
    }
    data.update(overrides)
    return data


def shoe_input(product_id="cloud-runner", **overrides) -> dict:
    data = product_input(
        product_id, name="Cloud Runner", category="shoes", summary="Lightweight runner.", material="Mesh upper",
        stretch=None, hero=False, modes=["rack", "avatar"],
        colorways=[{"id": "white", "label": "White", "hex": "#f4f4f4", "trimHex": "#cccccc"}],
        sizes=[
            {"id": "eu-40", "label": "40", "system": "EU", "provenance": "measured", "footLengthMm": 255, "garment": {}},
            {"id": "eu-42", "label": "42", "system": "EU", "provenance": "measured", "footLengthMm": 268, "garment": {}},
        ],
        defaultSizeId="eu-40", compareSizeIds=None, easeBands={},
        asset={"kind": "shoe", "finish": "mesh", "version": 1, "coversFootCm": 9, "fittedSizeIds": []},
    )
    data.pop("compareSizeIds")
    data.update(overrides)
    return data


def _insert(db, data: dict, garment: bool = True):
    from app.schema.product import ProductCreate
    from app.services.admin.product import _apply, _new_colourway

    payload = ProductCreate.model_validate(data)
    item = Product()
    _apply(item, payload)
    for position, colour in enumerate(payload.colorways):
        row = _new_colourway(colour, position)
        if garment:
            row.garment_image_url = GARMENT_URL
            row.garment_image_public_id = f"rackfit/garments/{payload.id}.{colour.id}"
            row.garment_image_version = "1"
        item.colourways.append(row)
    db.add(item)
    db.commit()
    return item


@pytest.fixture
def product(db):
    """Halo Bomber (lilac available with a garment picture, black unavailable) and a shoe."""
    item = _insert(db, product_input())
    _insert(db, shoe_input())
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


def new_customer(email=None, **values) -> str:
    """A confirmed customer. Returns the id."""
    import uuid

    from app.models.customer import Customer
    with SessionLocal() as session:
        customer = Customer(**{
            "name": "Ada Obi", "email": email or f"{uuid.uuid4().hex}@example.com", "hashed_password": "x",
            "email_verified": True, "token_version": 1, **values,
        })
        session.add(customer)
        session.commit()
        return customer.id


def sign_in(client, customer_id=None, email=None, **values) -> str:
    """Signs this client in with the cookie, as a browser would be."""
    from app.services.customer.cookies import access_cookie_name
    from app.utils.token import create_customer_access_token
    customer_id = customer_id or new_customer(email, **values)
    client.cookies.set(access_cookie_name(), create_customer_access_token(customer_id, 1))
    client.headers["Origin"] = ORIGIN["Origin"]
    return customer_id


def as_admin() -> dict:
    """Headers for a signed-in admin."""
    from app.models.admin import Admin
    from app.utils.token import create_access_token
    with SessionLocal() as session:
        if not session.query(Admin).first():
            session.add(Admin(first_name="A", last_name="B", email="admin@rackfit.test", hashed_password="x", is_super_admin=True))
            session.commit()
    return {"Authorization": f"Bearer {create_access_token({'email': 'admin@rackfit.test'})}"}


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
