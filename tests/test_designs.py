"""Shoppers' own tees, the community lookbook, likes, reports and the admin's review tools."""
import asyncio
import json
from io import BytesIO

import httpx
import pytest
import respx
from PIL import Image
from sqlalchemy import select

from app.models.design import Design
from app.utils import cloudinary as storage
from tests.conftest import ORIGIN, as_admin, form, make_photo, sign_in, transparent_png
from tests.test_try_on import mock_clothsy

ARTWORK = {"front": {"objects": [{"type": "text", "text": "slow sun club"}]}, "back": None}


@pytest.fixture
def pictures(monkeypatch):
    """Stands in for Cloudinary and keeps what was stored."""
    stored, version = {}, iter(range(1, 1000))

    async def upload(data, public_id, folder=None):
        full = f"{folder}/{public_id}"
        stored[full] = data
        n = str(next(version))
        return storage.StoredImage(url=f"https://res.cloudinary.com/demo/{full}?v={n}", public_id=full, version=n,
                                   width=600, height=800, format="png", bytes=len(data))

    async def delete(public_id):
        stored.pop(public_id, None)

    monkeypatch.setattr(storage, "upload_image", upload)
    monkeypatch.setattr(storage, "delete_image", delete)
    monkeypatch.setattr(storage, "is_configured", lambda: True)
    return stored


def files(*sides, artwork=ARTWORK):
    out = {side: (f"{side}.png", transparent_png(), "image/png") for side in sides}
    if artwork is not None:
        out["artwork"] = ("artwork.json", json.dumps(artwork).encode(), "application/json")
    return out


async def create(client, title="Slow sun club", publish=False, sides=("front", "preview"), **fields):
    data = {"title": title, "publish": str(publish).lower(), **fields}
    return await client.post("/api/v1/designs", data=data, files=files(*sides))


async def published(client, **fields) -> str:
    return (await create(client, publish=True, **fields)).json()["data"]["id"]


async def lookbook(client, query="") -> list:
    return (await client.get(f"/api/v1/lookbook{query}")).json()["data"]["designs"]


async def test_draft_then_publish_live(client, cache, pictures):
    sign_in(client, name="Ada Obi")
    draft = (await create(client, description="For slow days", colour_id="iris")).json()["data"]
    assert draft["status"] == "draft" and draft["artwork"] == ARTWORK
    assert await lookbook(client) == []
    assert (await client.get(f"/api/v1/lookbook/{draft['id']}")).status_code == 404   # A draft does not exist for others

    done = await client.post(f"/api/v1/designs/{draft['id']}/publish")
    assert done.json()["data"]["status"] == "published"                               # At once: no approval
    client.cookies.clear()
    shown = (await lookbook(client))[0]
    assert shown["title"] == "Slow sun club" and shown["designer"] == "Ada" and shown["liked"] is False
    assert shown["front_url"] and shown["back_url"] is None and shown["variant_id"] == f"design.{draft['id']}"
    assert "artwork" not in shown and "@example.com" not in str(shown) and "Obi" not in str(shown)
    assert (await client.get(f"/api/v1/lookbook/{draft['id']}")).status_code == 200


async def test_pictures_are_redrawn_before_they_are_stored(client, redis_cache, pictures):
    sign_in(client)
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (6.0, 27.0, 0.0)}
    data = files("front")
    data["preview"] = ("me.jpg", make_photo(exif=exif), "image/jpeg")
    design = (await client.post("/api/v1/designs", data={"title": "T"}, files=data)).json()["data"]
    preview = Image.open(BytesIO(pictures[f"rackfit/designs/{design['id']}.preview"]))
    assert preview.format == "PNG" and not preview.getexif()
    front = Image.open(BytesIO(pictures[f"rackfit/designs/{design['id']}.front"]))
    assert front.mode == "RGBA" and front.getpixel((0, 0))[3] == 0                    # Still transparent


@pytest.mark.parametrize("change, message", [
    ({"title": "   "}, "title"), ({"title": "x" * 81}, "80 characters"),
    ({"front": b"<svg onload=alert(1)>"}, "could not be read"), ({"front": "tiny"}, "at least 320"),
    ({"artwork": b"[1, 2]"}, "JSON object"), ({"artwork": b'{"a": "\\u0000"}'}, "JSON object"),
    ({"artwork": b"{" * 100000}, "JSON object"),
])
async def test_bad_designs_are_refused(client, redis_cache, pictures, db, change, message):
    sign_in(client)
    data = files("front", "preview")
    if "front" in change:
        data["front"] = ("a.png", transparent_png((50, 50)) if change["front"] == "tiny" else change["front"], "image/png")
    if "artwork" in change:
        data["artwork"] = ("a.json", change["artwork"], "application/json")
    response = await client.post("/api/v1/designs", data={"title": change.get("title", "Good")}, files=data)
    assert response.status_code == 400 and message in response.json()["message"]
    assert pictures == {} and db.execute(select(Design.id)).all() == []


async def test_publishing_needs_artwork_and_a_preview(client, redis_cache, pictures):
    sign_in(client)
    assert (await create(client, publish=True, sides=("front",))).status_code == 400
    draft = (await create(client, sides=("preview",))).json()["data"]
    assert (await client.post(f"/api/v1/designs/{draft['id']}/publish")).status_code == 400


async def test_large_artwork_is_accepted(client, redis_cache, pictures):
    """Pictures inside the design data make it bigger than an ordinary form field may be (1 MB)."""
    sign_in(client)
    big = {"front": {"src": "data:image/webp;base64," + "A" * 3_000_000}}
    response = await client.post("/api/v1/designs", data={"title": "Big"}, files=files("front", artwork=big))
    assert response.status_code == 201


async def test_edit_unpublish_delete(client, cache, pictures):
    sign_in(client)
    design_id = await published(client)
    url = f"/api/v1/designs/{design_id}"
    changed = (await client.patch(url, data={"title": "New title"})).json()["data"]
    assert changed["title"] == "New title" and changed["status"] == "published" and changed["artwork"] == ARTWORK
    assert (await lookbook(client))[0]["title"] == "New title"                        # Not the cached page
    mine = (await client.get("/api/v1/designs")).json()["data"]
    assert mine["total"] == 1 and "artwork" not in mine["designs"][0]

    await client.post(f"{url}/unpublish")
    assert await lookbook(client) == []
    assert (await client.delete(url)).status_code == 200
    assert pictures == {} and (await client.get(url)).status_code == 404


async def test_designs_belong_to_their_maker(client, redis_cache, pictures):
    sign_in(client)
    design_id = await published(client)
    sign_in(client)
    url = f"/api/v1/designs/{design_id}"
    for response in (await client.get(url), await client.patch(url, data={"title": "Mine now"}),
                     await client.post(f"{url}/unpublish"), await client.delete(url)):
        assert response.status_code == 404
    assert len(await lookbook(client)) == 1


async def test_likes_count_once_and_popular_sorts(client, cache, pictures):
    sign_in(client)
    first, second = await published(client, title="First"), await published(client, title="Second")
    url = f"/api/v1/lookbook/{first}/like"
    results = await asyncio.gather(*(client.put(url) for _ in range(3)))
    assert results[-1].json()["data"] == {"liked": True, "likes": 1}
    await cache.delete("lookbook:v1:2:popular:1:24")
    assert [d["title"] for d in await lookbook(client)] == ["Second", "First"]
    popular = await lookbook(client, "?sort=popular")
    assert [d["title"] for d in popular] == ["First", "Second"] and [d["liked"] for d in popular] == [True, False]
    sign_in(client)
    assert [d["liked"] for d in await lookbook(client, "?sort=popular")] == [False, False]   # Never someone else's likes
    assert (await client.delete(url)).json()["data"] == {"liked": False, "likes": 1}
    assert (await client.put(f"/api/v1/lookbook/{second}x/like")).status_code == 404


async def test_reports_hide_a_design_until_an_admin_decides(client, cache, pictures):
    owner = sign_in(client)
    design_id = await published(client)
    report = f"/api/v1/lookbook/{design_id}/report"
    assert (await client.post(report, json={"reason": "spam"})).status_code == 400            # Your own
    sign_in(client)
    for _ in range(3):  # One person cannot hide it alone
        await client.post(report, json={"reason": "offensive", "note": "Not nice"})
    assert len(await lookbook(client)) == 1
    for _ in range(2):
        sign_in(client)
        await client.post(report, json={"reason": "copied"})
    assert await lookbook(client) == []

    sign_in(client, owner)
    again = await client.post(f"/api/v1/designs/{design_id}/publish")
    assert again.status_code == 403 and again.json()["data"]["code"] == "DESIGN_HIDDEN"

    headers = as_admin()
    waiting = (await client.get("/api/v1/admin/designs?reported=true", headers=headers)).json()["data"]["designs"]
    assert waiting[0]["open_reports"] == 3 and waiting[0]["status"] == "hidden"
    await client.post(f"/api/v1/admin/designs/{design_id}/review", json={"action": "publish"}, headers=headers)
    assert len(await lookbook(client)) == 1
    sign_in(client)
    await client.post(report, json={"reason": "spam"})
    assert len(await lookbook(client)) == 1                                                    # Decided reports do not count again

    hidden = await client.post(f"/api/v1/admin/designs/{design_id}/review", json={"action": "hide", "reason": "Logo"}, headers=headers)
    assert hidden.json()["data"]["hidden_reason"] == "Logo" and await lookbook(client) == []


async def test_approval_can_be_turned_on_later(client, cache, pictures):
    headers = as_admin()
    await client.patch("/api/v1/admin/settings", json={"designs_need_approval": True}, headers=headers)
    sign_in(client)
    created = (await create(client, publish=True)).json()
    assert created["data"]["status"] == "pending" and "approval" in created["message"]
    assert await lookbook(client) == []
    design_id = created["data"]["id"]
    await client.post(f"/api/v1/admin/designs/{design_id}/review", json={"action": "publish"}, headers=headers)
    assert len(await lookbook(client)) == 1
    edited = await client.patch(f"/api/v1/designs/{design_id}", data={"title": "Something else"})
    assert edited.json()["data"]["status"] == "pending" and await lookbook(client) == []       # Checked again


async def test_admins_do_not_see_drafts(client, redis_cache, pictures):
    sign_in(client)
    draft = (await create(client)).json()["data"]["id"]
    headers = as_admin()
    assert (await client.get("/api/v1/admin/designs", headers=headers)).json()["data"]["designs"] == []
    assert (await client.get("/api/v1/admin/designs?status=draft", headers=headers)).status_code == 403
    assert (await client.post(f"/api/v1/admin/designs/{draft}/review", json={"action": "hide"}, headers=headers)).status_code == 404


async def test_a_design_can_be_tried_on_a_photo(client, cache, pictures, live, db):
    sign_in(client)
    design_id = await published(client)
    preview = db.execute(select(Design.preview_url)).scalar_one()
    sign_in(client)  # Somebody else tries it
    with respx.mock(assert_all_called=False) as router:
        _, starts, _ = mock_clothsy(router)
        fetched = router.get(preview).mock(return_value=httpx.Response(200, content=transparent_png()))
        response = await client.post("/api/v1/try-ons", data=form(variant=f"design.{design_id}"), headers=ORIGIN,
                                     files={"photo": ("me.jpg", make_photo(), "image/jpeg")})
    assert response.status_code == 202 and response.json()["data"]["variant_id"] == f"design.{design_id}"
    assert fetched.called and starts.called
    assert (await client.get(f"/api/v1/lookbook/{design_id}")).json()["data"]["try_ons"] == 1


async def test_only_published_designs_can_be_tried_by_others(client, redis_cache, pictures, simulated):
    sign_in(client)
    draft = (await create(client)).json()["data"]["id"]

    async def wear(key):
        response = await client.post("/api/v1/try-ons", data=form(key=key, variant=f"design.{draft}"), headers=ORIGIN,
                                     files={"photo": ("me.jpg", make_photo(), "image/jpeg")})
        return response.status_code
    assert await wear("key-000000000000mine") == 202
    sign_in(client)
    assert await wear("key-0000000000theirs") == 422


async def test_no_product_may_be_called_design(client, redis_cache):
    from tests.conftest import product_input
    response = await client.post("/api/v1/admin/products", json=product_input("design"), headers=as_admin())
    assert response.status_code == 422
