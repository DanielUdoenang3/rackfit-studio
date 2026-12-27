"""Admin dashboard API: auth, products, colourways, garment pictures, try-on statistics."""
from datetime import timedelta

import httpx
import pytest
import respx
from sqlalchemy import func, update

from app.models.try_on import CreditEvent, TryOn
from app.schema.admin import CreateAdmin
from app.services.admin.auth import create_admin_record
from app.utils import cloudinary as storage
from app.utils.cloudinary import StoredImage
from tests.conftest import CLOTHSY, make_photo, transparent_png

PASSWORD = "correct-horse-battery"


@pytest.fixture
def super_admin(db):
    return create_admin_record(
        CreateAdmin(first_name="Annabel", last_name="Eteng", email="Boss@RackFit.com", password=PASSWORD, is_super_admin=True), db
    )


async def login(client, email="boss@rackfit.com", password=PASSWORD):
    return await client.post("/api/v1/admin/auth/login", json={"email": email, "password": password})


async def auth(client, **kw):
    token = (await login(client, **kw)).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_cloudinary(monkeypatch):
    uploaded, deleted = [], []

    async def upload_image(data, public_id):
        uploaded.append(public_id)
        return StoredImage(
            url=f"https://res.cloudinary.com/demo/image/upload/v2/rackfit/garments/{public_id}.png",
            public_id=f"rackfit/garments/{public_id}", version="2", width=600, height=800, format="png", bytes=len(data),
        )

    async def delete_image(public_id):
        if public_id:
            deleted.append(public_id)

    monkeypatch.setattr(storage, "is_configured", lambda: True)
    monkeypatch.setattr(storage, "upload_image", upload_image)
    monkeypatch.setattr(storage, "delete_image", delete_image)
    return uploaded, deleted


# ─── Auth ───────────────────────────────────────────────────────────────────────

async def test_login_refresh_profile(client, redis_cache, super_admin):
    response = await login(client, email="BOSS@rackfit.com ")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["token_type"] == "bearer" and data["admin"]["email"] == "boss@rackfit.com"
    assert "hashed_password" not in str(data)

    profile = await client.get("/api/v1/admin/auth/profile", headers={"Authorization": f"Bearer {data['access_token']}"})
    assert profile.json()["data"]["is_super_admin"] is True

    refreshed = await client.post("/api/v1/admin/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert refreshed.status_code == 200 and refreshed.json()["data"]["access_token"]

    # A refresh token is not an access token, and the other way round
    as_access = await client.get("/api/v1/admin/auth/profile", headers={"Authorization": f"Bearer {data['refresh_token']}"})
    assert as_access.status_code == 401
    as_refresh = await client.post("/api/v1/admin/auth/refresh", json={"refresh_token": data["access_token"]})
    assert as_refresh.status_code == 401


async def test_wrong_password_and_unknown_email_look_the_same(client, redis_cache, super_admin):
    wrong = await login(client, password="nope-nope-nope")
    unknown = await login(client, email="ghost@rackfit.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["status"] == "failure"


async def test_super_admin_manages_admins(client, redis_cache, super_admin):
    headers = await auth(client)
    created = await client.post("/api/v1/admin/auth/admins", headers=headers, json={
        "first_name": "Emma", "last_name": "Udo", "email": "emma@rackfit.com", "password": "another-good-pass",
    })
    assert created.status_code == 201
    emma_id = created.json()["data"]["id"]

    duplicate = await client.post("/api/v1/admin/auth/admins", headers=headers, json={
        "first_name": "E", "last_name": "U", "email": "EMMA@rackfit.com", "password": "another-good-pass",
    })
    assert duplicate.status_code == 409

    emma = await auth(client, email="emma@rackfit.com", password="another-good-pass")
    forbidden = await client.get("/api/v1/admin/auth/admins", headers=emma)
    assert forbidden.status_code == 403 and forbidden.json()["status"] == "failure"

    await client.post(f"/api/v1/admin/auth/admins/{emma_id}/deactivate", headers=headers)
    assert (await client.get("/api/v1/admin/auth/profile", headers=emma)).status_code == 401
    assert (await login(client, email="emma@rackfit.com", password="another-good-pass")).status_code == 403


async def test_change_password(client, redis_cache, super_admin):
    headers = await auth(client)
    bad = await client.post("/api/v1/admin/auth/change-password", headers=headers, json={
        "current_password": "wrong", "new_password": "brand-new-password", "confirm_new_password": "brand-new-password",
    })
    assert bad.status_code == 400
    ok = await client.post("/api/v1/admin/auth/change-password", headers=headers, json={
        "current_password": PASSWORD, "new_password": "brand-new-password", "confirm_new_password": "brand-new-password",
    })
    assert ok.status_code == 200
    assert (await login(client, password="brand-new-password")).status_code == 200


async def test_admin_routes_need_a_token(client, redis_cache):
    for method, path in [("GET", "/api/v1/admin/products"), ("GET", "/api/v1/admin/try-ons/stats"), ("GET", "/api/v1/admin/clothsy/account")]:
        response = await client.request(method, path)
        assert response.status_code == 401
        assert response.json() == {"status": "failure", "status_code": 401, "message": "Not authenticated", "data": {}}


# ─── Try-on statistics ──────────────────────────────────────────────────────────

async def test_try_on_list_and_stats(client, cache, super_admin, db):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    for i, (status, code) in enumerate([("ready", None), ("ready", None), ("failed", "GENERATION_FAILED"), ("failed", "TIMED_OUT"), ("pending", None)]):
        db.add(TryOn(idempotency_key=f"k{i}", variant_id="halo-bomber.lilac", title="Halo Bomber, Lilac",
                     consent_version="2026-12-15", status=status, failure_code=code, created_at=now - timedelta(seconds=60),
                     finished_at=now - timedelta(seconds=30) if status != "pending" else None, expires_at=now + timedelta(hours=1)))
    db.add_all([CreditEvent(try_on_id="a", change=-1, reason="started") for _ in range(4)] + [CreditEvent(try_on_id="a", change=1, reason="provider_failed")])
    db.commit()

    headers = await auth(client)
    listing = (await client.get("/api/v1/admin/try-ons?status=failed", headers=headers)).json()["data"]
    assert listing["pagination"]["total"] == 2
    assert "customer_id" not in listing["try_ons"][0]

    stats = (await client.get("/api/v1/admin/try-ons/stats?days=7", headers=headers)).json()["data"]
    assert len(stats["series"]) == 7
    assert stats["totals"] == {"started": 5, "ready": 2, "failed": 2, "timed_out": 1, "credits_spent": 4, "credits_returned": 1, "credits_used": 3}
    assert stats["failures_by_code"] == {"GENERATION_FAILED": 1, "TIMED_OUT": 1}
    assert stats["speed"]["finished"] == 2 and stats["speed"]["within_target_share"] == 1.0


async def test_clothsy_account(client, redis_cache, super_admin, live):
    headers = await auth(client)
    with respx.mock() as router:
        router.get(f"{CLOTHSY}/account").mock(return_value=httpx.Response(200, json={"credits": 97, "scope": "tryon"}))
        data = (await client.get("/api/v1/admin/clothsy/account", headers=headers)).json()["data"]
    assert {k: data[k] for k in ("mode", "connected", "credits", "scope")} == {"mode": "live", "connected": True, "credits": 97, "scope": "tryon"}
    assert data["checked_at"]


async def test_clothsy_account_when_simulated(client, redis_cache, super_admin, simulated):
    headers = await auth(client)
    data = (await client.get("/api/v1/admin/clothsy/account", headers=headers)).json()["data"]
    assert data["connected"] is False and data["mode"] == "simulated"


async def test_swagger_authorize_button(client, redis_cache, super_admin):
    """The /docs Authorize button posts a form to /auth/token."""
    ok = await client.post("/api/v1/admin/auth/token", data={"username": "boss@rackfit.com", "password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["token_type"] == "bearer"
    profile = await client.get("/api/v1/admin/auth/profile", headers={"Authorization": f"Bearer {ok.json()['access_token']}"})
    assert profile.status_code == 200
    bad = await client.post("/api/v1/admin/auth/token", data={"username": "boss@rackfit.com", "password": "wrong"})
    assert bad.status_code == 401


async def test_plain_error_has_empty_data(client, redis_cache):
    response = await client.get("/api/v1/products/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"status": "failure", "status_code": 404, "message": "Product not found.", "data": {}}


