"""
Photo try-on: the six requests and the ten rules, including every case the integration guide
(Section 9) says must be tested by hand.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

import httpx
import pytest
import respx
from PIL import Image
from sqlalchemy import func, select, update

from app.models.try_on import CreditEvent, TryOn
from app.services import worker
from app.services.photo import clean_photo
from app.services.customer.cookies import access_cookie_name
from app.utils.failures import Failure
from tests.conftest import CLOTHSY, GARMENT_URL, ORIGIN, form, make_photo, sign_in, transparent_png



with_customer = sign_in


async def start(client, key="key-0000000000000001", photo=None, **overrides):
    if access_cookie_name() not in client.cookies:
        sign_in(client)
    files = {"photo": ("me.jpg", photo if photo is not None else make_photo(), "image/jpeg")}
    return await client.post("/api/v1/try-ons", data=form(key=key, **overrides), files=files, headers=ORIGIN)


def mock_clothsy(router, *, start_status=202, job_status="success", result_url="https://api.clothsyai.fabricvton.com/i/eyJ1"):
    router.get(GARMENT_URL).mock(return_value=httpx.Response(200, content=transparent_png(), headers={"content-type": "image/png"}))
    uploads = router.post(f"{CLOTHSY}/images").mock(return_value=httpx.Response(201, json={"id": "img_1", "expiresAt": "x"}))
    starts = router.post(f"{CLOTHSY}/tryons").mock(
        return_value=httpx.Response(start_status, json={"id": "cl_job_1", "status": "pending", "pollUrl": "/tryons/cl_job_1"})
        if start_status < 400 else httpx.Response(start_status, json={"error": "Server error", "code": "INTERNAL_ERROR"})
    )
    checks = router.get(f"{CLOTHSY}/tryons/cl_job_1").mock(
        return_value=httpx.Response(200, json={"status": job_status, "resultUrl": result_url})
    )
    return uploads, starts, checks


async def quota_used(cache, customer_id):
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    return await cache.read_counter(f"quota:customer:{customer_id}:{day}")


# ─── The happy path (simulated) ─────────────────────────────────────────────────

async def test_simulated_try_on_end_to_end(client, cache, product, simulated, db):
    response = await start(client)
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "success" and body["status_code"] == 202
    job = body["data"]
    assert set(job) == {"id", "status", "variant_id", "image_url", "simulated", "failure", "created_at", "expires_at"}
    assert job["status"] == "pending" and job["simulated"] is True and job["image_url"] is None and job["failure"] is None
    assert job["variant_id"] == "halo-bomber.lilac"

    assert response.headers["cache-control"] == "no-store"

    db.execute(update(TryOn).values(created_at=func.now() - timedelta(seconds=5)))
    db.commit()
    polled = (await client.get(f"/api/v1/try-ons/{job['id']}")).json()["data"]
    assert polled["status"] == "ready"
    assert polled["image_url"] == f"/api/v1/try-ons/{job['id']}/image"

    picture = await client.get(polled["image_url"])
    assert picture.status_code == 200
    assert picture.headers["content-type"] == "image/png"
    assert picture.headers["cache-control"] == "private, no-store"
    assert picture.headers["content-disposition"] == 'inline; filename="rackfit-ai-preview"'
    assert picture.headers["x-content-type-options"] == "nosniff"
    Image.open(BytesIO(picture.content)).verify()


# ─── Rule 1: one key means one job ──────────────────────────────────────────────

async def test_two_identical_requests_at_once_make_one_job_and_spend_one_credit(client, cache, product, live, db):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        _, starts, _ = mock_clothsy(router)
        first, second = await asyncio.gather(start(client), start(client))
    assert first.status_code == second.status_code == 202
    assert first.json()["data"]["id"] == second.json()["data"]["id"]
    assert db.execute(select(func.count()).select_from(TryOn)).scalar_one() == 1
    assert starts.call_count == 1
    assert await quota_used(cache, customer_id) == 1
    assert db.execute(select(func.count()).select_from(CreditEvent)).scalar_one() == 1


async def test_clothsy_gets_its_own_stable_idempotency_key(client, cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        _, starts, _ = mock_clothsy(router)
        await start(client)
    key = starts.calls[0].request.headers["Idempotency-Key"]
    assert 8 <= len(key) <= 128 and "key-0000000000000001" not in key


# ─── Rule 7: give back only what was not spent ──────────────────────────────────

async def test_failed_start_gives_the_try_back_and_the_key_works_again(client, cache, product, live, db):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router, start_status=500)
        failed = await start(client)
    assert failed.status_code == 502
    assert failed.json()["data"] == {"code": "PROVIDER_UNAVAILABLE", "retryable": True}
    assert await quota_used(cache, customer_id) == 0
    assert db.execute(select(func.count()).select_from(TryOn)).scalar_one() == 0

    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        retried = await start(client)
    assert retried.status_code == 202
    assert await quota_used(cache, customer_id) == 1


async def test_clearing_during_the_upload_does_not_give_the_try_back(client, cache, product, live, db):
    customer_id = with_customer(client)

    async def clear_then_fail(request):
        # The shopper presses "remove" while the photo is uploading
        await client.delete("/api/v1/session-media", headers=ORIGIN)
        return httpx.Response(500)

    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        router.post(f"{CLOTHSY}/tryons").mock(side_effect=clear_then_fail)
        response = await start(client)
    assert response.status_code == 502
    assert await quota_used(cache, customer_id) == 1  # Not given back


async def test_clearing_a_running_job_does_not_give_the_try_back(client, cache, product, live, db):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        await start(client)
    cleared = await client.delete("/api/v1/session-media", headers=ORIGIN)
    assert cleared.json()["data"] == {"cleared": 1}
    assert await quota_used(cache, customer_id) == 1
    assert "set-cookie" not in cleared.headers  # Still signed in


async def test_clothsy_failure_gives_the_try_back_once(client, cache, product, live, db):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router, job_status="failed")
        job_id = (await start(client)).json()["data"]["id"]
        first = (await client.get(f"/api/v1/try-ons/{job_id}")).json()
        db.execute(update(TryOn).values(last_polled_at=None)); db.commit()
        await cache.delete(f"poll:{job_id}")
        await client.get(f"/api/v1/try-ons/{job_id}")
    assert first["status_code"] == 200  # A failed try-on is still a 200
    assert first["data"]["status"] == "failed"
    assert first["data"]["failure"]["code"] == "GENERATION_FAILED"
    assert first["data"]["failure"]["retryable"] is True
    assert await quota_used(cache, customer_id) == 0
    changes = db.execute(select(CreditEvent.change).order_by(CreditEvent.id)).scalars().all()
    assert changes == [-1, 1]


async def test_timeout_is_reported_and_not_given_back(client, cache, product, live, db):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router, job_status="pending")
        job_id = (await start(client)).json()["data"]["id"]
    db.execute(update(TryOn).values(created_at=func.now() - timedelta(minutes=5)))
    db.commit()
    job = (await client.get(f"/api/v1/try-ons/{job_id}")).json()["data"]
    assert job["status"] == "failed" and job["failure"]["code"] == "TIMED_OUT"
    assert await quota_used(cache, customer_id) == 1


# ─── Rule 4: a job belongs to one customer ───────────────────────────────────────

async def test_another_customer_gets_404_for_the_job_and_its_picture(client, cache, product, simulated, db):
    job_id = (await start(client)).json()["data"]["id"]
    db.execute(update(TryOn).values(status="ready"))
    db.commit()
    assert (await client.get(f"/api/v1/try-ons/{job_id}/image")).status_code == 200

    with_customer(client)  # Someone else
    for path in (f"/api/v1/try-ons/{job_id}", f"/api/v1/try-ons/{job_id}/image"):
        response = await client.get(path)
        assert response.status_code == 404
        assert response.json()["data"]["code"] == "NOT_FOUND"


async def test_signed_out_means_session_required(client, cache, simulated):
    response = await client.get("/api/v1/try-ons/1b0f6a4e-6c1c-4a35-9a0e-0d7b5f0c9a11")
    assert response.status_code == 401 and response.json()["data"]["code"] == "SESSION_REQUIRED"


async def test_signed_out_start_is_refused(client, cache, product, simulated):
    response = await client.post(
        "/api/v1/try-ons", data=form(), files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN
    )
    assert response.status_code == 401
    assert response.json()["message"] == "Sign in to try pieces on your photo."


# ─── Many pieces on one photo ───────────────────────────────────────────────────

async def again(client, previous, key="key-00000000000again", **overrides):
    return await client.post("/api/v1/try-ons", data=form(key=key, previous_try_on_id=previous, **overrides), headers=ORIGIN)


async def test_the_next_piece_reuses_the_photo(client, cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        uploads, starts, _ = mock_clothsy(router)
        first = (await start(client)).json()["data"]["id"]
        assert uploads.call_count == 2                 # garment and person
        second = await again(client, first)
        assert second.status_code == 202 and second.json()["data"]["id"] != first
        assert uploads.call_count == 2                 # Nothing uploaded again
        assert starts.call_count == 2
    assert "img_1" not in second.text                  # Clothsy's ids stay private


async def test_reusing_a_photo_checks_owner_consent_and_age(client, cache, product, simulated, db):
    first = (await start(client)).json()["data"]["id"]
    assert (await again(client, first, adult="false")).json()["data"]["code"] == "CONSENT_REQUIRED"
    assert (await again(client, first)).status_code == 202
    both = await start(client, key="key-0000000000000both", previous_try_on_id=first)
    assert both.json()["data"]["code"] == "INVALID_REQUEST"
    neither = await client.post("/api/v1/try-ons", data=form(key="key-000000000neither"), headers=ORIGIN)
    assert neither.json()["data"]["code"] == "INVALID_REQUEST"

    owner = client.cookies.get(access_cookie_name())
    with_customer(client)  # Someone else cannot be dressed in my photo
    assert (await again(client, first)).json()["data"]["code"] == "NOT_FOUND"
    client.cookies.set(access_cookie_name(), owner)
    db.execute(update(TryOn).values(expires_at=func.now() - timedelta(seconds=1)))
    db.commit()
    assert (await again(client, first, key="key-0000000000expired")).json()["data"]["code"] == "INVALID_REQUEST"


async def test_a_photo_clothsy_no_longer_has_asks_for_a_new_one(client, cache, product, live):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        first = (await start(client)).json()["data"]["id"]
        router.post(f"{CLOTHSY}/tryons").mock(return_value=httpx.Response(400, json={"error": "x", "code": "INVALID_IMAGE_ID"}))
        response = await again(client, first)
    assert response.json()["data"]["code"] == "INVALID_REQUEST"
    assert await quota_used(cache, customer_id) == 1  # The second try was given back


# ─── Rule 2: redraw every photo ─────────────────────────────────────────────────

def test_photo_with_location_comes_out_without_it_and_upright():
    exif = Image.Exif()
    exif[0x0112] = 6                      # Orientation: rotate 90°
    exif[0x8825] = {1: "N", 2: (6.0, 27.0, 0.0)}  # GPS
    original = make_photo(size=(800, 400), exif=exif)
    assert Image.open(BytesIO(original)).getexif().get(0x8825)

    cleaned = Image.open(BytesIO(clean_photo(original)))
    assert cleaned.format == "JPEG"
    assert not cleaned.getexif()           # No EXIF at all, so no location
    assert cleaned.size == (400, 800)      # Turned the right way up


@pytest.mark.parametrize(
    "payload, code",
    [
        (b"hello, this is text", "UNSUPPORTED_IMAGE"),  # A text file renamed to .jpg
        (b"", "UNSUPPORTED_IMAGE"),                      # An empty file
        ("webp", "UNSUPPORTED_IMAGE"),                   # A WebP
        ("small", "IMAGE_TOO_SMALL"),
    ],
)
async def test_bad_files_are_refused(client, redis_cache, product, simulated, payload, code):
    if payload == "webp":
        payload = make_photo("WEBP")
    elif payload == "small":
        payload = make_photo(size=(200, 200))
    response = await start(client, photo=payload)
    assert response.json()["data"]["code"] == code


async def test_file_over_4mb_is_refused(client, redis_cache, product, simulated):
    response = await start(client, photo=b"\xff" * (4 * 1024 * 1024 + 300 * 1024))
    assert response.status_code == 413
    assert response.json()["data"]["code"] == "IMAGE_TOO_LARGE"


async def test_bad_file_costs_nothing(client, cache, product, simulated):
    customer_id = with_customer(client)
    await start(client, photo=b"not an image")
    assert await quota_used(cache, customer_id) == 0


# ─── Request checks ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "overrides, code",
    [
        ({"adult": "false"}, "CONSENT_REQUIRED"),
        ({"photo_rights": ""}, "CONSENT_REQUIRED"),
        ({"consent_version": "2025-01-01"}, "CONSENT_REQUIRED"),
        ({"idempotency_key": "short"}, "INVALID_REQUEST"),
        ({"idempotency_key": "bad key with spaces!!"}, "INVALID_REQUEST"),
        ({"variant_id": "halo-bomber.black"}, "PRODUCT_UNAVAILABLE"),     # colour not available
        ({"variant_id": "cloud-runner.white"}, "PRODUCT_UNAVAILABLE"),    # shoes: no photo mode
        ({"variant_id": "../../secrets"}, "PRODUCT_UNAVAILABLE"),
        ({"variant_id": "nope.nope"}, "PRODUCT_UNAVAILABLE"),
    ],
)
async def test_request_checks(client, redis_cache, product, simulated, overrides, code):
    with_customer(client)
    data = form(**overrides)
    response = await client.post(
        "/api/v1/try-ons", data=data, files={"photo": ("me.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN
    )
    assert response.json()["data"]["code"] == code


# ─── Rule 5: check where changes come from ──────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Origin": "https://evil.example"}, {"Origin": "http://testserver"}])
async def test_foreign_or_missing_origin_is_forbidden(client, redis_cache, product, simulated, headers):
    with_customer(client)
    del client.headers["Origin"]
    post = await client.post("/api/v1/try-ons", data=form(), files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=headers)
    delete = await client.delete("/api/v1/session-media", headers=headers)
    assert post.status_code == delete.status_code == 403
    assert post.json()["data"]["code"] == "FORBIDDEN"


# ─── Rule 6: limits ─────────────────────────────────────────────────────────────

async def test_daily_customer_limit(client, cache, product, simulated, monkeypatch):
    from app.utils.settings import settings
    monkeypatch.setattr(settings, "TRYON_SESSION_DAILY_LIMIT", 2)
    with_customer(client)
    assert (await start(client, key="key-000000000000000a")).status_code == 202
    assert (await start(client, key="key-000000000000000b")).status_code == 202
    third = await start(client, key="key-000000000000000c")
    assert third.status_code == 429 and third.json()["data"]["code"] == "QUOTA_REACHED"
    status = (await client.get("/api/v1/photo-status")).json()["data"]
    assert status == {"mode": "simulated", "remaining": 0, "sign_in_required": False}


async def test_minute_limit_sends_retry_after(client, cache, product, simulated, monkeypatch):
    from app.utils.settings import settings
    monkeypatch.setattr(settings, "TRYON_GLOBAL_MINUTE_LIMIT", 1)
    with_customer(client)
    await start(client, key="key-000000000000000a")
    limited = await start(client, key="key-000000000000000b")
    assert limited.status_code == 429
    data = limited.json()["data"]
    assert data["code"] == "RATE_LIMITED" and data["retryable"] is True
    assert int(limited.headers["retry-after"]) == data["retry_after_seconds"] >= 1


async def test_last_try_cannot_be_taken_twice(client, cache, product, simulated, monkeypatch):
    from app.utils.settings import settings
    monkeypatch.setattr(settings, "TRYON_GLOBAL_DAILY_LIMIT", 1)
    with_customer(client)
    results = await asyncio.gather(*(start(client, key=f"key-00000000000000{i:02d}") for i in range(5)))
    assert sorted(r.status_code for r in results) == [202, 429, 429, 429, 429]


# ─── Rule 8: fetch pictures only from Clothsy ───────────────────────────────────

@pytest.mark.parametrize(
    "url, allowed",
    [
        ("https://cdn.clothsyai.fabricvton.com/r/1.jpg", True),
        ("https://clothsyai.fabricvton.com/r/1.jpg", True),
        ("https://api.clothsyai.fabricvton.com.evil.example/r/1.jpg", False),
        ("http://cdn.clothsyai.fabricvton.com/r/1.jpg", False),
        ("https://169.254.169.254/latest/meta-data", False),
        ("https://evilclothsyai.fabricvton.com/x.jpg", False),
        ("https://user:pw@cdn.clothsyai.fabricvton.com/x.jpg", False),
        ("", False),
    ],
)
def test_only_clothsy_links_are_opened(live, url, allowed):
    assert live.is_theirs(url) is allowed


async def test_a_false_result_link_fails_the_job(client, cache, product, live, db):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router, result_url="https://api.clothsyai.fabricvton.com.evil.example/x.jpg")
        job_id = (await start(client)).json()["data"]["id"]
        job = (await client.get(f"/api/v1/try-ons/{job_id}")).json()["data"]
    assert job["status"] == "failed" and job["image_url"] is None


async def test_live_picture_is_streamed_unchanged_without_the_key(client, cache, product, live):
    with_customer(client)
    picture = make_photo()
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        fetch = router.get("https://api.clothsyai.fabricvton.com/i/eyJ1").mock(
            return_value=httpx.Response(200, content=picture, headers={"content-type": "image/jpeg"})
        )
        job_id = (await start(client)).json()["data"]["id"]
        job = (await client.get(f"/api/v1/try-ons/{job_id}")).json()["data"]
        assert job["status"] == "ready" and job["simulated"] is False
        response = await client.get(job["image_url"])
    assert response.status_code == 200 and response.content == picture
    assert response.headers["content-type"] == "image/jpeg"
    assert "authorization" not in fetch.calls[0].request.headers
    # Rule 9: Clothsy's link and job number never reach the browser
    assert "clothsy" not in str(job).lower()


async def test_expired_result(client, cache, product, simulated, db):
    job_id = (await start(client)).json()["data"]["id"]
    db.execute(update(TryOn).values(status="ready", expires_at=func.now() - timedelta(seconds=1)))
    db.commit()
    assert (await client.get(f"/api/v1/try-ons/{job_id}")).json()["data"]["status"] == "expired"
    image = await client.get(f"/api/v1/try-ons/{job_id}/image")
    assert image.status_code == 410 and image.json()["data"]["code"] == "EXPIRED"


# ─── Clothsy errors and retries ─────────────────────────────────────────────────

@pytest.mark.parametrize(
    "status, body, code",
    [
        # Clothsy's real error shape: {"error": "<human text>", "code": "<CODE>"}
        (402, {"error": "No credits left.", "code": "INSUFFICIENT_CREDITS"}, "PROVIDER_OUT_OF_CREDITS"),
        (401, {"error": "Invalid key.", "code": "INVALID_API_KEY"}, "PROVIDER_NOT_CONFIGURED"),
        (422, {"error": "Please use a clear photo of one adult person.", "code": "PERSON_PHOTO_REJECTED"}, "PHOTO_REJECTED"),
        (422, {"error": "Not available.", "code": "IMAGE_REJECTED"}, "PHOTO_REJECTED"),
        (422, {"error": "Not available for try-on.", "code": "GARMENT_REJECTED"}, "GARMENT_REJECTED"),
        (403, {"error": "Consent.", "code": "CONSENT_REQUIRED"}, "CONSENT_REQUIRED"),
        (400, {"error": "SOMETHING_NEW happened", "code": "SOMETHING_NEW"}, "PROVIDER_UNAVAILABLE"),
        (400, {"error": "Old nested shape", "error_nested": 1}, "PROVIDER_UNAVAILABLE"),
    ],
)
async def test_clothsy_errors_are_mapped(client, redis_cache, product, live, status, body, code):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        router.post(f"{CLOTHSY}/tryons").mock(return_value=httpx.Response(status, json=body))
        response = await start(client)
    assert response.json()["data"]["code"] == code
    assert "SOMETHING_NEW" not in response.text  # Their error text never reaches the browser


async def test_expired_garment_upload_is_sent_again(client, cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        uploads, _, _ = mock_clothsy(router)
        route = router.post(f"{CLOTHSY}/tryons").mock(side_effect=[
            httpx.Response(400, json={"error": "Image id expired.", "code": "INVALID_IMAGE_ID"}),
            httpx.Response(202, json={"id": "cl_job_1", "status": "pending"}),
        ])
        response = await start(client)
    assert response.status_code == 202
    assert route.call_count == 2
    assert uploads.call_count == 3  # garment, person, garment again


async def test_failed_poll_with_message_is_generation_failed(client, cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        router.get(f"{CLOTHSY}/tryons/cl_job_1").mock(return_value=httpx.Response(200, json={
            "id": "cl_job_1", "status": "failed", "resultUrl": None,
            "message": "That try-on did not finish. Your credit has been returned.",
        }))
        job_id = (await start(client)).json()["data"]["id"]
        job = (await client.get(f"/api/v1/try-ons/{job_id}")).json()["data"]
    assert job["failure"]["code"] == "GENERATION_FAILED"
    assert "Your credit" not in str(job)  # Clothsy's text never reaches the browser


async def test_retries_then_succeeds_with_the_same_key(client, redis_cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        route = router.post(f"{CLOTHSY}/tryons").mock(side_effect=[
            httpx.Response(503), httpx.ConnectError("lost"), httpx.Response(202, json={"id": "cl_job_1", "status": "pending"}),
        ])
        response = await start(client)
    assert response.status_code == 202
    keys = {call.request.headers["Idempotency-Key"] for call in route.calls}
    assert route.call_count == 3 and len(keys) == 1


async def test_clothsys_reason_is_logged_but_never_shown(client, redis_cache, product, live, caplog):
    """START_FAILED is retried three times. Our log says why; the shopper only sees our own message."""
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        route = router.post(f"{CLOTHSY}/tryons").mock(return_value=httpx.Response(
            502, json={"error": "The try-on could not be started.", "code": "START_FAILED"}))
        response = await start(client)
    assert route.call_count == 3 and response.status_code == 502
    assert response.json()["data"]["code"] == "PROVIDER_UNAVAILABLE"
    assert "START_FAILED: The try-on could not be started." in caplog.text
    assert "START_FAILED" not in response.text and "could not be started" not in response.text

    sent = json.loads(route.calls[0].request.content)  # Exactly what Clothsy's documentation asks for
    assert set(sent) == {"personImageId", "garmentImageId", "title", "consent"} and sent["consent"] is True


async def test_long_retry_after_is_passed_on(client, redis_cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        route = router.post(f"{CLOTHSY}/tryons").mock(return_value=httpx.Response(429, headers={"Retry-After": "30"}))
        response = await start(client)
    assert route.call_count == 1
    assert response.status_code == 429 and response.headers["retry-after"] == "30"


async def test_garment_upload_is_reused(client, cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        uploads, _, _ = mock_clothsy(router)
        await start(client, key="key-000000000000000a")
        router.post(f"{CLOTHSY}/tryons").mock(return_value=httpx.Response(202, json={"id": "cl_job_2"}))
        await start(client, key="key-000000000000000b")
    # 2 person photos + 1 garment picture (reused the second time)
    assert uploads.call_count == 3


# ─── The worker ─────────────────────────────────────────────────────────────────

async def test_worker_finishes_a_job_nobody_asks_about(client, cache, product, live, db):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router)
        job_id = (await start(client)).json()["data"]["id"]
        await worker.run_once()
    db.expire_all()
    assert db.get(TryOn, job_id).status == "ready"


async def test_worker_gives_back_a_failed_try(client, cache, product, live, db):
    customer_id = with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        mock_clothsy(router, job_status="failed")
        await start(client)
        await worker.run_once()
    assert await quota_used(cache, customer_id) == 0


async def test_poll_lock_stops_double_asking(client, cache, product, live):
    with_customer(client)
    with respx.mock(assert_all_called=False) as router:
        _, _, checks = mock_clothsy(router, job_status="pending")
        job_id = (await start(client)).json()["data"]["id"]
        await asyncio.gather(*(client.get(f"/api/v1/try-ons/{job_id}") for _ in range(5)), worker.run_once())
    assert checks.call_count == 1


async def test_expired_jobs_are_anonymised(client, cache, product, simulated, db):
    job_id = (await start(client)).json()["data"]["id"]
    db.execute(update(TryOn).values(expires_at=func.now() - timedelta(seconds=1)))
    db.commit()
    assert worker.anonymise_expired() == 1
    db.expire_all()
    job = db.get(TryOn, job_id)
    assert job.customer_id is None and job.result_url is None and job.provider_person_id is None


# ─── Status ─────────────────────────────────────────────────────────────────────

async def test_photo_status_off_without_a_key(client, redis_cache, monkeypatch):
    from app.utils.settings import settings
    monkeypatch.setattr(settings, "PHOTO_PROVIDER", "clothsy")
    monkeypatch.setattr(settings, "CLOTHSY_API_KEY", "")
    response = await client.get("/api/v1/photo-status")
    assert response.status_code == 200 and response.json()["data"] == {"mode": "off", "remaining": 0, "sign_in_required": True}
    with_customer(client)
    started = await client.post("/api/v1/try-ons", data=form(), files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert started.json()["data"]["code"] == "PROVIDER_NOT_CONFIGURED"


async def test_health(client, cache):
    body = (await client.get("/api/v1/health")).json()
    assert body["data"]["ok"] is True and body["data"]["cache"] == cache.backend


async def test_every_error_code_is_known():
    from app.utils.failures import FAILURES
    assert len(FAILURES) == 20
    assert Failure("SOMETHING_ELSE").code == "INTERNAL"


async def test_worker_sleeps_when_idle_so_neon_can_scale_to_zero(client, cache, product, simulated, db, monkeypatch):
    """With nothing running, the worker must send no database queries at all."""
    from sqlalchemy import event

    from app.services import wakeup
    from app.utils.database import engine

    wakeup.reset()
    queries = []
    listener = lambda *args: queries.append(1)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    monkeypatch.setattr(worker, "HOUSEKEEPING_SECONDS", 3600)
    task = asyncio.create_task(worker.finish_jobs(pause=0.05))
    try:
        await asyncio.sleep(0.3)           # Startup pass + first housekeeping, then idle
        queries.clear()
        await asyncio.sleep(0.5)           # Idle: ten pauses' worth of time
        assert queries == []               # ...and not a single query

        job_id = (await start(client)).json()["data"]["id"]   # A try-on wakes it
        db.execute(update(TryOn).values(created_at=func.now() - timedelta(seconds=5)))
        db.commit()
        for _ in range(40):
            await asyncio.sleep(0.05)
            db.expire_all()
            if db.get(TryOn, job_id).status == "ready":
                break
        assert db.get(TryOn, job_id).status == "ready"     # Finished with nobody polling

        await asyncio.sleep(0.2)
        queries.clear()
        await asyncio.sleep(0.5)
        assert queries == []               # Back to sleep
    finally:
        task.cancel()
        event.remove(engine, "before_cursor_execute", listener)
        wakeup.reset()


async def test_a_large_photo_never_touches_the_disk(client, redis_cache, product, simulated, monkeypatch):
    """Rule 3: uploads stay in memory. A spooled file rolling over to disk fails the test."""
    import tempfile

    def no_disk(self):
        raise AssertionError("an upload was written to disk")

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", no_disk)
    big = make_photo(size=(2600, 3400))          # Comfortably over 1 MB as a JPEG
    while len(big) < 2 * 1024 * 1024:
        big = big + b"\0" * (1024 * 1024)        # Pad: still decodes, now ~2-3 MB
    assert 1024 * 1024 < len(big) < 4 * 1024 * 1024
    response = await start(client, photo=big)
    assert response.status_code == 202
