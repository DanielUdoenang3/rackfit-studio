"""Customer accounts, emailed codes, sessions, measurements and saved pieces."""
import re

import pytest
from sqlalchemy import func, select, update

from app.models.customer import Customer, CustomerOtp
from app.services import email as mail
from app.utils.background import finish_background
from tests.conftest import ORIGIN, as_admin, sign_in

ADA = {"name": "Ada Obi", "email": "Ada@Example.com", "password": "correct horse"}


async def code_from(outbox) -> str:
    await finish_background()
    return re.search(r">(\d{6})<", outbox[-1]["html"]).group(1)


async def register(client, outbox, **changes) -> str:
    response = await client.post("/api/v1/auth/register", json={**ADA, **changes})
    assert response.status_code == 201, response.text
    return await code_from(outbox)


async def confirmed(client, outbox) -> dict:
    code = await register(client, outbox)
    return (await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": code})).json()["data"]


def reason(response) -> str:
    return response.json()["data"].get("code")


# ─── Registering ────────────────────────────────────────────────────────────────

async def test_register_confirm_and_use_the_account(client, cache, outbox, db):
    code = await register(client, outbox)
    message = outbox[0]
    assert message["to"] == ["ada@example.com"] and message["from"] == "RackFit <hello@rackfit.test>"
    assert code not in message["subject"]                  # Not readable on a locked phone

    # Not usable until confirmed
    early = await client.post("/api/v1/auth/login", json={"email": ADA["email"], "password": ADA["password"]})
    assert early.status_code == 403 and reason(early) == "EMAIL_NOT_VERIFIED"

    done = await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": code})
    assert done.status_code == 200
    data = done.json()["data"]
    assert data["customer"]["email"] == "ada@example.com" and data["customer"]["display_name"] == "Ada"
    cookies = done.headers.get_list("set-cookie")
    assert len(cookies) == 2 and all("HttpOnly" in c and "SameSite=lax" in c for c in cookies)
    assert "Path=/api/v1/auth" in cookies[1]

    assert (await client.get("/api/v1/me")).json()["data"]["name"] == "Ada Obi"     # By cookie
    client.cookies.clear()
    assert (await client.get("/api/v1/me")).status_code == 401
    bearer = {"Authorization": f"Bearer {data['access_token']}"}
    assert (await client.get("/api/v1/me", headers=bearer)).status_code == 200      # By token

    stored = db.execute(select(Customer)).scalar_one()
    assert stored.hashed_password.startswith("$2b$")
    assert code not in db.execute(select(CustomerOtp.code_digest)).scalar_one()


async def test_production_cookies_are_secure(client, cache, outbox, monkeypatch):
    from app.utils.settings import settings
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    code = await register(client, outbox)
    done = await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": code})
    access, refresh = done.headers.get_list("set-cookie")
    assert access.startswith("__Host-rackfit_access=") and "Secure" in access and "Path=/;" in access
    assert refresh.startswith("__Secure-rackfit_refresh=") and "Secure" in refresh


@pytest.mark.parametrize("changes, field", [
    ({"email": "nope"}, "email"), ({"password": "short"}, "password"), ({"name": "  "}, "name"),
    ({"password": "é" * 40}, "password"), ({"is_admin": True}, "is_admin"),
])
async def test_register_checks(client, redis_cache, outbox, changes, field):
    response = await client.post("/api/v1/auth/register", json={**ADA, **changes})
    assert response.status_code == 422
    assert response.json()["data"]["errors"][0]["field"] == field
    assert outbox == []


async def test_a_taken_email_is_refused_and_an_unconfirmed_one_starts_again(client, cache, outbox):
    first = await register(client, outbox)
    too_soon = await client.post("/api/v1/auth/register", json=ADA)
    assert too_soon.status_code == 429 and too_soon.json()["data"]["retry_after_seconds"] == 60
    await clear_waits(cache)
    second = await register(client, outbox, password="another password")
    if first != second:
        old = await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": first})
        assert reason(old) == "INVALID_CODE"
    assert (await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": second})).status_code == 200
    taken = await client.post("/api/v1/auth/register", json=ADA)
    assert taken.status_code == 409 and reason(taken) == "EMAIL_TAKEN"


async def clear_waits(cache):
    from app.services.customer.auth import RESET, VERIFY, _email_key
    for purpose in (VERIFY, RESET):
        await cache.delete(f"code-wait:{purpose}:{_email_key('ada@example.com')}")


# ─── Codes ──────────────────────────────────────────────────────────────────────

async def test_five_wrong_guesses_end_a_code(client, cache, outbox):
    code = await register(client, outbox)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert reason(await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": wrong})) == "INVALID_CODE"
    right = await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": code})
    assert right.status_code == 400


async def test_an_old_code_does_not_work(client, cache, outbox, db):
    code = await register(client, outbox)
    db.execute(update(CustomerOtp).values(expires_at=func.now()))
    db.commit()
    assert (await client.post("/api/v1/auth/verify-email", json={"email": ADA["email"], "otp": code})).status_code == 400


async def test_a_verification_code_cannot_reset_a_password(client, cache, outbox):
    code = await register(client, outbox)
    assert (await client.post("/api/v1/auth/verify-reset-otp", json={"email": ADA["email"], "otp": code})).status_code == 400


async def test_unknown_emails_cannot_be_probed(client, cache, outbox):
    await confirmed(client, outbox)
    outbox.clear()
    for path in ("forgot-password", "resend-otp"):
        await clear_waits(cache)
        known = await client.post(f"/api/v1/auth/{path}", json={"email": ADA["email"]})
        unknown = await client.post(f"/api/v1/auth/{path}", json={"email": "nobody@example.com"})
        assert known.json() == unknown.json()
    await finish_background()
    assert [m["to"] for m in outbox] == [["ada@example.com"]]  # Only the reset code


async def test_email_trouble_never_breaks_a_request(client, cache, monkeypatch):
    tries = []

    def broken(message):
        tries.append(1)
        raise ConnectionError("down")

    monkeypatch.setattr(mail.resend.Emails, "send", broken)
    assert (await client.post("/api/v1/auth/register", json=ADA)).status_code == 201
    await finish_background()
    assert len(tries) == 3


# ─── Signing in ─────────────────────────────────────────────────────────────────

async def test_login_refresh_logout(client, cache, outbox):
    await confirmed(client, outbox)
    client.cookies.clear()
    wrong = await client.post("/api/v1/auth/login", json={"email": ADA["email"], "password": "wrong password"})
    nobody = await client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong password"})
    assert wrong.status_code == 401 and wrong.json() == nobody.json()

    assert (await client.post("/api/v1/auth/login", json={"email": "ADA@example.com", "password": ADA["password"]})).status_code == 200
    refreshed = await client.post("/api/v1/auth/refresh")  # The browser sends only the cookie
    assert refreshed.status_code == 200 and refreshed.json()["data"]["access_token"]
    await client.post("/api/v1/auth/logout")
    assert (await client.get("/api/v1/me")).status_code == 401
    ended = await client.post("/api/v1/auth/refresh")
    assert ended.status_code == 401 and reason(ended) == "SIGN_IN_REQUIRED"


async def test_too_many_sign_ins_are_stopped(client, cache, outbox):
    await confirmed(client, outbox)
    for _ in range(10):
        await client.post("/api/v1/auth/login", json={"email": ADA["email"], "password": "wrong password"})
    blocked = await client.post("/api/v1/auth/login", json={"email": ADA["email"], "password": ADA["password"]})
    assert blocked.status_code == 429 and blocked.headers["retry-after"]


async def test_customers_and_admins_cannot_use_each_others_tokens(client, cache, outbox):
    data = await confirmed(client, outbox)
    client.cookies.clear()
    for token in (data["access_token"], data["refresh_token"]):
        assert (await client.get("/api/v1/admin/orders", headers={"Authorization": f"Bearer {token}"})).status_code == 401
    assert (await client.get("/api/v1/me", headers=as_admin())).status_code == 401
    refresh_as_access = {"Authorization": f"Bearer {data['refresh_token']}"}
    assert (await client.get("/api/v1/me", headers=refresh_as_access)).status_code == 401


async def test_a_change_made_with_the_cookie_must_come_from_our_site(client, cache, outbox):
    data = await confirmed(client, outbox)
    for headers in ({}, {"Origin": "https://evil.example"}):
        response = await client.patch("/api/v1/me", json={"name": "Hacked"}, headers=headers)
        assert response.status_code == 403
    assert (await client.patch("/api/v1/me", json={"name": "Ada O"}, headers=ORIGIN)).status_code == 200
    client.cookies.clear()  # A Bearer token is never sent by accident, so it needs no Origin
    bearer = {"Authorization": f"Bearer {data['access_token']}"}
    assert (await client.patch("/api/v1/me", json={"name": "Ada"}, headers=bearer)).status_code == 200


# ─── Passwords ──────────────────────────────────────────────────────────────────

async def test_forgotten_password(client, cache, outbox):
    old = await confirmed(client, outbox)
    client.cookies.clear()
    await client.post("/api/v1/auth/forgot-password", json={"email": ADA["email"]})
    code = await code_from(outbox)
    token = (await client.post("/api/v1/auth/verify-reset-otp", json={"email": ADA["email"], "otp": code})).json()["data"]["reset_token"]
    assert (await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})).status_code == 401  # Only for resetting

    body = {"reset_token": token, "new_password": "brand new password"}
    assert (await client.post("/api/v1/auth/reset-password", json=body)).status_code == 200
    again = await client.post("/api/v1/auth/reset-password", json=body)
    assert again.status_code == 400 and reason(again) == "RESET_EXPIRED"          # Works once

    assert (await client.get("/api/v1/me", headers={"Authorization": f"Bearer {old['access_token']}"})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": old["refresh_token"]})).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": ADA["email"], "password": ADA["password"]})).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": ADA["email"], "password": "brand new password"})).status_code == 200


async def test_change_password_keeps_this_device_signed_in(client, cache, outbox):
    old = await confirmed(client, outbox)
    wrong = await client.post("/api/v1/auth/change-password", headers=ORIGIN,
                              json={"current_password": "nope nope", "new_password": "brand new password"})
    assert wrong.status_code == 400
    done = await client.post("/api/v1/auth/change-password", headers=ORIGIN,
                             json={"current_password": ADA["password"], "new_password": "brand new password"})
    assert done.status_code == 200
    assert (await client.get("/api/v1/me")).status_code == 200
    client.cookies.clear()
    assert (await client.get("/api/v1/me", headers={"Authorization": f"Bearer {old['access_token']}"})).status_code == 401


# ─── Profile, measurements, saved pieces ────────────────────────────────────────

async def test_profile_phone_and_address(client, redis_cache):
    sign_in(client)
    address = {"name": "Ada Obi", "phone": "0803 123 4567", "street": "12 Allen Avenue", "city": "Ikeja", "state": "lagos state"}
    data = (await client.patch("/api/v1/me", json={"phone": "2348031234567", "default_address": address, "display_name": "ada.o"})).json()["data"]
    assert data["phone"] == "+2348031234567" and data["display_name"] == "ada.o"
    assert data["default_address"]["state"] == "Lagos" and data["default_address"]["phone"] == "+2348031234567"
    for bad in ({"phone": "12345"}, {"default_address": {**address, "state": "Texas"}}, {"name": None}, {"email": "x@y.com"}):
        assert (await client.patch("/api/v1/me", json=bad)).status_code == 422


BODY = {"preset": "woman", "volume": 62.5, "chest": 96, "waist": 78.5, "hip": 104, "shoulder": 41,
        "measured": ["chest", "waist"], "unit": "in", "skin_tone": "tone-5"}


async def test_measurements_are_saved_replaced_and_deleted(client, redis_cache):
    sign_in(client)
    assert (await client.get("/api/v1/me/measurements")).json()["data"] == {"measurements": None}
    saved = (await client.put("/api/v1/me/measurements", json=BODY)).json()["data"]["measurements"]
    assert {k: saved[k] for k in BODY} == BODY
    changed = (await client.put("/api/v1/me/measurements", json={**BODY, "waist": 80, "measured": []})).json()["data"]["measurements"]
    assert changed["waist"] == 80 and changed["measured"] == []
    assert (await client.get("/api/v1/me/measurements")).json()["data"]["measurements"] == changed

    sign_in(client)  # Somebody else sees nothing
    assert (await client.get("/api/v1/me/measurements")).json()["data"] == {"measurements": None}
    assert "waist" not in (await client.get("/api/v1/admin/customers", headers=as_admin())).text  # Nor do admins
    assert (await client.put("/api/v1/me/measurements", json={**BODY, "waist": 5})).status_code == 422
    assert (await client.delete("/api/v1/me/measurements")).status_code == 200


async def test_saved_pieces(client, redis_cache, product, db):
    sign_in(client)
    lilac = {"product_id": "halo-bomber", "colour_id": "lilac", "size_id": "m"}
    shoe = {"product_id": "cloud-runner", "colour_id": "white", "size_id": "eu-42"}
    await client.post("/api/v1/me/saved", json=lilac)
    data = (await client.post("/api/v1/me/saved", json={**lilac, "size_id": "xxl"})).json()["data"]
    assert data["total"] == 1 and data["items"][0]["size_id"] == "xxl"       # Another size replaces
    for bad in ({**lilac, "size_id": "s"}, {**lilac, "product_id": "nope"}):
        assert (await client.post("/api/v1/me/saved", json=bad)).status_code == 404

    synced = (await client.post("/api/v1/me/saved/sync", json={"items": [lilac, shoe, {**shoe, "product_id": "gone"}]})).json()["data"]
    assert synced["total"] == 2
    assert next(i for i in synced["items"] if i["product_id"] == "halo-bomber")["size_id"] == "xxl"  # The account wins

    assert (await client.delete("/api/v1/me/saved/halo-bomber/lilac")).json()["data"]["total"] == 1
    assert (await client.delete("/api/v1/me/saved")).json()["data"]["total"] == 0


async def test_every_customer_page_needs_signing_in(client, redis_cache):
    for method, path in [
        ("GET", "/me"), ("GET", "/me/measurements"), ("GET", "/me/saved"), ("GET", "/cart"), ("POST", "/cart/items"),
        ("GET", "/orders"), ("POST", "/orders"), ("GET", "/orders/x"), ("POST", "/orders/x/pay"), ("POST", "/payments/verify"),
        ("GET", "/designs"), ("POST", "/designs"), ("PUT", "/lookbook/x/like"), ("POST", "/lookbook/x/report"),
    ]:
        response = await client.request(method, f"/api/v1{path}", headers=ORIGIN)
        assert response.status_code in (401, 422), (method, path)
        if response.status_code == 401:
            assert reason(response) == "SIGN_IN_REQUIRED"


async def test_every_admin_page_needs_an_admin(client, redis_cache):
    from app.main import app
    sign_in(client)
    checked = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/v1/admin/") or path.endswith(("/login", "/token", "/refresh")):
            continue
        for method in route.methods - {"HEAD"}:
            response = await client.request(method, path.replace("{", "").replace("}", ""))
            assert response.status_code == 401, (method, path, response.status_code)
            checked += 1
    assert checked > 30
