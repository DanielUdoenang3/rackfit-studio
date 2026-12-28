"""Products in the frontend's catalogue shape: public reads, admin management, pictures, import."""
import json

import pytest
from sqlalchemy import text

from app.utils import cloudinary as storage
from tests.conftest import ORIGIN, form, make_photo, product_input, shoe_input, sign_in, transparent_png
from tests.test_admin import auth, fake_cloudinary, super_admin  # noqa: F401  (fixtures)

PRODUCT_KEYS = {
    "id", "name", "category", "summary", "material", "stretch", "price", "hero", "fresh", "modes",
    "colorways", "sizes", "defaultSizeId", "easeBands", "asset", "rights", "stock",
}


# ─── Public shape ───────────────────────────────────────────────────────────────

async def test_public_product_has_exactly_the_frontend_shape(client, cache, product):
    data = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert set(data) == PRODUCT_KEYS | {"compareSizeIds"}
    assert data["price"] == {"amount": 45000.0, "currency": "NGN", "placeholder": True}
    assert data["compareSizeIds"] == ["m", "xxl"]
    assert data["easeBands"]["chest"] == {"min": 8.0, "max": 14.0, "critical": True}
    assert data["asset"] == {"kind": "top", "finish": "nylon", "version": 1, "coversFootCm": 0.0, "fittedSizeIds": ["m", "xxl"]}

    lilac = data["colorways"][0]
    assert lilac == {"id": "lilac", "label": "Lilac", "hex": "#b9a3e3", "trimHex": "#2b2140", "available": True, "photo": True}

    size = data["sizes"][0]
    assert set(size) == {"id", "label", "system", "garment", "provenance", "available"}  # No footLengthMm for a top
    assert size["garment"] == {"chest": 108.0, "waist": 100.0, "length": 62.0, "sleeve": 61.0, "shoulder": 46.0}

    # Nothing backend-only leaks to the shop
    assert "uuid" not in data and "isActive" not in data and "garmentImageUrl" not in lilac


async def test_colours_keep_the_order_they_were_sent_in(client, cache, super_admin):  # noqa: F811
    headers = await auth(client)
    data = product_input()
    data["colorways"] = [
        {"id": c, "label": c.title(), "hex": "#111111", "trimHex": "#222222"} for c in ("zinc", "amber", "moss", "lilac")
    ]
    await client.post("/api/v1/admin/products/import", headers=headers, json={"products": [data]})
    await client.post("/api/v1/admin/products/halo-bomber/colourways", headers=headers,
                      json={"id": "coral", "label": "Coral", "hex": "#ff7f50", "trimHex": "#222222"})
    product = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert [c["id"] for c in product["colorways"]] == ["zinc", "amber", "moss", "lilac", "coral"]


async def test_optional_fields_are_left_out_never_null(client, cache, product):
    shoe = (await client.get("/api/v1/products/cloud-runner")).json()["data"]
    assert "compareSizeIds" not in shoe          # zod .optional() refuses null
    assert shoe["stretch"] is None               # ...but stretch is .nullable(): null is meaningful
    assert shoe["sizes"][0]["footLengthMm"] == 255
    assert "picture" not in shoe["colorways"][0]


async def test_category_filter_and_hidden_products(client, cache, product, db):
    tops = (await client.get("/api/v1/products?category=tops")).json()["data"]
    assert [p["id"] for p in tops["products"]] == ["halo-bomber"]
    shoes = (await client.get("/api/v1/products?category=shoes")).json()["data"]
    assert [p["id"] for p in shoes["products"]] == ["cloud-runner"]
    assert (await client.get("/api/v1/products?category=hats")).status_code == 400

    db.execute(text("UPDATE products SET is_active = false WHERE slug = 'cloud-runner'"))
    db.commit()
    from app.services.product import invalidate_catalogue
    await invalidate_catalogue(cache, "cloud-runner")
    assert (await client.get("/api/v1/products")).json()["data"]["total"] == 1
    assert (await client.get("/api/v1/products/cloud-runner")).status_code == 404


# ─── Admin: create and validate ─────────────────────────────────────────────────

async def test_admin_creates_a_product_in_the_frontend_shape(client, cache, super_admin):  # noqa: F811
    headers = await auth(client)
    created = await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    assert created.status_code == 201
    data = created.json()["data"]
    assert data["id"] == "halo-bomber" and data["isActive"] is True and data["uuid"]
    assert data["colorways"][0]["variantId"] == "halo-bomber.lilac"
    assert data["colorways"][0]["photo"] is False        # No garment picture yet

    public = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert set(public) == PRODUCT_KEYS | {"compareSizeIds"}

    dup = await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    assert dup.status_code == 409


async def test_the_frontend_catalogue_shape_imports_as_is(client, cache, super_admin):  # noqa: F811
    """Colourways from schema.ts may carry `photo` and `picture`; they are accepted and ignored."""
    headers = await auth(client)
    data = product_input()
    data["colorways"][0].update({"photo": True, "picture": "/assets/stills/halo-lilac.webp"})
    assert (await client.post("/api/v1/admin/products", headers=headers, json=data)).status_code == 201


def _with(**changes):
    return product_input(**changes)


@pytest.mark.parametrize(
    "payload, message",
    [
        (_with(sizes=[product_input()["sizes"][0]] * 2), "duplicate size id"),
        (_with(defaultSizeId="xl"), "defaultSizeId is not one of the sizes"),
        (_with(compareSizeIds=["m", "xl"]), "unknown compare size xl"),
        (_with(asset={"kind": "top", "finish": "nylon", "version": 1, "fittedSizeIds": ["s"]}), "unknown fitted size s"),
        (_with(easeBands={"chest": {"min": 8, "max": 14, "critical": False}}), "needs at least one critical ease band"),
        (shoe_input(modes=["rack", "photo"]), "the photo provider documents garments only"),
        (_with(colorways=[product_input()["colorways"][0]] * 2), "duplicate colour id"),
        (_with(colorways=[]), "at least 1"),
        (_with(easeBands={"chest": {"min": 14, "max": 8, "critical": True}}), "ease band min must be below max"),
        (_with(easeBands={"elbow": {"min": 1, "max": 2, "critical": True}}), "Input should be"),
        (_with(category="hats"), "Input should be"),
        (_with(modes=["rack", "teleport"]), "Input should be"),
        (_with(id="Halo Bomber"), "lowercase letters"),
        (_with(unknownField=1), "Extra inputs are not permitted"),
    ],
)
async def test_catalogue_rules_are_enforced(client, redis_cache, super_admin, payload, message):  # noqa: F811
    headers = await auth(client)
    response = await client.post("/api/v1/admin/products", headers=headers, json=payload)
    assert response.status_code == 422
    assert message in json.dumps(response.json()["data"]["errors"])


@pytest.mark.parametrize(
    "size_patch, message",
    [
        ({"garment": {"chest": 400}}, "less than or equal to 320"),
        ({"garment": {"sleeve": -1}}, "greater than or equal to 0"),
        ({"footLengthMm": 100}, "greater than or equal to 150"),
        ({"system": "UK"}, "Input should be"),
        ({"provenance": "guessed"}, "Input should be"),
    ],
)
async def test_size_rules_are_enforced(client, redis_cache, super_admin, size_patch, message):  # noqa: F811
    headers = await auth(client)
    data = product_input()
    data["sizes"][0].update(size_patch)
    response = await client.post("/api/v1/admin/products", headers=headers, json=data)
    assert response.status_code == 422 and message in json.dumps(response.json())


async def test_hex_colours_are_stored_lowercase(client, redis_cache, super_admin):  # noqa: F811
    headers = await auth(client)
    data = product_input()
    data["colorways"][0].update({"hex": "#B9A3E3", "trimHex": "#2B2140"})
    created = (await client.post("/api/v1/admin/products", headers=headers, json=data)).json()["data"]
    assert created["colorways"][0]["hex"] == "#b9a3e3" and created["colorways"][0]["trimHex"] == "#2b2140"
    bad = product_input()
    bad["colorways"][0]["hex"] = "purple"
    assert (await client.post("/api/v1/admin/products", headers=headers, json=bad | {"id": "other"})).status_code == 422


# ─── Admin: update ──────────────────────────────────────────────────────────────

async def test_partial_update_is_checked_against_the_whole_product(client, cache, super_admin):  # noqa: F811
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    url = "/api/v1/admin/products/halo-bomber"

    renamed = await client.patch(url, headers=headers, json={"name": "Halo Bomber Jacket", "stretch": None, "fresh": True})
    assert renamed.status_code == 200
    data = renamed.json()["data"]
    assert data["name"] == "Halo Bomber Jacket" and data["stretch"] is None and data["fresh"] is True

    # Replacing sizes with ones that no longer contain defaultSizeId is refused, and nothing changes
    broken = await client.patch(url, headers=headers, json={"sizes": [{"id": "s", "label": "S", "system": "alpha", "provenance": "estimated"}]})
    assert broken.status_code == 422
    assert "defaultSizeId is not one of the sizes" in json.dumps(broken.json())
    assert len((await client.get(url, headers=headers)).json()["data"]["sizes"]) == 2

    # Clearing the A/B pair removes the key from the shop's copy
    await client.patch(url, headers=headers, json={"compareSizeIds": None})
    assert "compareSizeIds" not in (await client.get("/api/v1/products/halo-bomber")).json()["data"]

    # Turning off fit guidance is fine; turning it on without a critical band is not
    await client.patch(url, headers=headers, json={"modes": ["rack", "avatar"], "easeBands": {}})
    refused = await client.patch(url, headers=headers, json={"modes": ["rack", "fit"]})
    assert refused.status_code == 422


async def test_renaming_and_hiding_clear_the_shop_caches(client, cache, super_admin):  # noqa: F811
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    assert (await client.get("/api/v1/products/halo-bomber")).status_code == 200      # Now cached

    await client.patch("/api/v1/admin/products/halo-bomber", headers=headers, json={"id": "halo-jacket"})
    assert (await client.get("/api/v1/products/halo-bomber")).status_code == 404
    assert (await client.get("/api/v1/products/halo-jacket")).status_code == 200

    await client.patch("/api/v1/admin/products/halo-jacket", headers=headers, json={"isActive": False})
    assert (await client.get("/api/v1/products/halo-jacket")).status_code == 404
    assert (await client.get("/api/v1/products")).json()["data"]["total"] == 0


# ─── Admin: colourways and pictures ─────────────────────────────────────────────

async def test_colourways(client, cache, super_admin):  # noqa: F811
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    base = "/api/v1/admin/products/halo-bomber/colourways"
    added = await client.post(base, headers=headers, json={"id": "sand", "label": "Sand", "hex": "#D8C3A5", "trimHex": "#8a7a62"})
    assert added.status_code == 201 and added.json()["data"]["hex"] == "#d8c3a5"
    assert (await client.post(base, headers=headers, json={"id": "sand", "label": "Sand", "hex": "#d8c3a5", "trimHex": "#8a7a62"})).status_code == 409

    updated = await client.patch(f"{base}/sand", headers=headers, json={"available": False, "trimHex": "#FFFFFF"})
    assert updated.json()["data"]["available"] is False and updated.json()["data"]["trimHex"] == "#ffffff"

    assert (await client.delete(f"{base}/sand", headers=headers)).status_code == 200
    assert (await client.delete(f"{base}/black", headers=headers)).status_code == 200
    last = await client.delete(f"{base}/lilac", headers=headers)
    assert last.status_code == 400 and "at least one colourway" in last.json()["message"]


async def test_garment_picture_turns_photo_on_and_off(client, cache, super_admin, fake_cloudinary):  # noqa: F811
    uploaded, deleted = fake_cloudinary
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    url = "/api/v1/admin/products/halo-bomber/colourways/lilac/garment-image"

    upload = await client.post(url, headers=headers, files={"file": ("lilac.png", transparent_png(), "image/png")})
    assert upload.status_code == 200 and upload.json()["data"]["photo"] is True
    assert uploaded == ["halo-bomber.lilac"]
    public = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert public["colorways"][0]["photo"] is True

    removed = await client.delete(url, headers=headers)
    assert removed.json()["data"]["photo"] is False
    assert deleted == ["rackfit/garments/halo-bomber.lilac"]


async def test_colour_picture_is_served_as_picture(client, cache, super_admin, fake_cloudinary):  # noqa: F811
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    url = "/api/v1/admin/products/halo-bomber/colourways/lilac/picture"
    await client.post(url, headers=headers, files={"file": ("lilac.webp", transparent_png(), "image/png")})
    picture = (await client.get("/api/v1/products/halo-bomber")).json()["data"]["colorways"][0]["picture"]
    assert picture.startswith("https://res.cloudinary.com/") and picture.endswith("halo-bomber.lilac.picture.png")
    await client.delete(url, headers=headers)
    assert "picture" not in (await client.get("/api/v1/products/halo-bomber")).json()["data"]["colorways"][0]


async def test_picture_upload_checks(client, redis_cache, super_admin, fake_cloudinary, monkeypatch):  # noqa: F811
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    url = "/api/v1/admin/products/halo-bomber/colourways/lilac/garment-image"
    assert (await client.post(url, headers=headers, files={"file": ("x.png", b"not an image", "image/png")})).status_code == 400
    assert (await client.post(url, headers=headers, files={"file": ("x.png", make_photo("PNG", (100, 100)), "image/png")})).status_code == 400
    missing = "/api/v1/admin/products/halo-bomber/colourways/teal/garment-image"
    assert (await client.post(missing, headers=headers, files={"file": ("x.png", transparent_png(), "image/png")})).status_code == 404
    monkeypatch.setattr(storage, "is_configured", lambda: False)
    off = await client.post(url, headers=headers, files={"file": ("x.png", transparent_png(), "image/png")})
    assert off.status_code == 503 and "CLOUDINARY_URL" in off.json()["message"]


async def test_deleting_a_product_removes_its_pictures(client, cache, super_admin, fake_cloudinary):  # noqa: F811
    _, deleted = fake_cloudinary
    headers = await auth(client)
    await client.post("/api/v1/admin/products", headers=headers, json=product_input())
    await client.post("/api/v1/admin/products/halo-bomber/colourways/lilac/garment-image", headers=headers,
                      files={"file": ("l.png", transparent_png(), "image/png")})
    await client.post("/api/v1/admin/products/halo-bomber/colourways/lilac/picture", headers=headers,
                      files={"file": ("l.png", transparent_png(), "image/png")})
    assert (await client.delete("/api/v1/admin/products/halo-bomber", headers=headers)).status_code == 200
    assert sorted(deleted) == ["rackfit/garments/halo-bomber.lilac", "rackfit/garments/halo-bomber.lilac.picture"]


# ─── Import ─────────────────────────────────────────────────────────────────────

async def test_import_creates_updates_and_keeps_pictures(client, cache, super_admin, fake_cloudinary):  # noqa: F811
    headers = await auth(client)
    first = await client.post("/api/v1/admin/products/import", headers=headers,
                              json={"products": [product_input(), shoe_input()]})
    assert first.status_code == 200
    assert first.json()["data"] == {"created": ["halo-bomber", "cloud-runner"], "updated": [], "prices_kept": []}
    await client.post("/api/v1/admin/products/halo-bomber/colourways/lilac/garment-image", headers=headers,
                      files={"file": ("l.png", transparent_png(), "image/png")})

    # Re-import: name changed, black removed, sand added. Lilac keeps its garment picture.
    changed = product_input(name="Halo Bomber II")
    changed["colorways"] = [changed["colorways"][0], {"id": "sand", "label": "Sand", "hex": "#d8c3a5", "trimHex": "#8a7a62"}]
    second = await client.post("/api/v1/admin/products/import", headers=headers, json={"products": [changed]})
    assert second.json()["data"] == {"created": [], "updated": ["halo-bomber"], "prices_kept": []}

    product = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert product["name"] == "Halo Bomber II"
    assert [(c["id"], c["photo"]) for c in product["colorways"]] == [("lilac", True), ("sand", False)]


async def test_import_is_all_or_nothing(client, cache, super_admin):  # noqa: F811
    headers = await auth(client)
    bad = shoe_input(modes=["photo"])
    response = await client.post("/api/v1/admin/products/import", headers=headers, json={"products": [product_input(), bad]})
    assert response.status_code == 422
    assert (await client.get("/api/v1/products")).json()["data"]["total"] == 0
    dup = await client.post("/api/v1/admin/products/import", headers=headers, json={"products": [product_input(), product_input()]})
    assert dup.status_code == 400


async def test_import_script_loads_products_and_garment_pictures(client, cache, fake_cloudinary, tmp_path):  # noqa: F811
    from app.scripts.import_catalogue import run

    uploaded, _ = fake_cloudinary
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([product_input(), shoe_input()]))
    garments = tmp_path / "garments"
    garments.mkdir()
    (garments / "halo-bomber.lilac.png").write_bytes(transparent_png())
    (garments / "notes.txt").write_text("ignored")

    assert await run(catalogue, garments, None) == 0
    assert uploaded == ["halo-bomber.lilac"]
    product = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert product["colorways"][0]["photo"] is True


async def test_import_script_refuses_an_invalid_catalogue(cache, tmp_path, capsys):
    from app.scripts.import_catalogue import run

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps({"products": [product_input(defaultSizeId="nope")]}))
    assert await run(catalogue, None, None) == 1
    assert "defaultSizeId is not one of the sizes" in capsys.readouterr().err


# ─── Photo try-on uses the catalogue ────────────────────────────────────────────

async def test_try_on_follows_the_catalogue(client, cache, product, simulated, super_admin):  # noqa: F811
    sign_in(client)
    ok = await client.post("/api/v1/try-ons", data=form(), files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert ok.status_code == 202

    headers = await auth(client)
    await client.patch("/api/v1/admin/products/halo-bomber", headers=headers, json={"modes": ["rack", "avatar", "fit"]})
    refused = await client.post("/api/v1/try-ons", data=form(key="key-000000000000000z"),
                                files={"photo": ("a.jpg", make_photo(), "image/jpeg")}, headers=ORIGIN)
    assert refused.json()["data"]["code"] == "PRODUCT_UNAVAILABLE"
