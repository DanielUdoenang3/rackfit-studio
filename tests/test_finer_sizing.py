"""Tolerance, stretch, toe shape, foot width, brands with size charts, and the wider body profile."""
import pytest

from tests.conftest import as_admin, product_input, shoe_input, sign_in

ADMIN = "/api/v1/admin"
NEW = {"tolerance", "stretchPercent", "toeShape", "brand", "brandId"}


def data(reply, status=200):
    assert reply.status_code == status, reply.text
    return reply.json()["data"]


async def brand(client, brand_id="rackfit", name="RackFit"):
    return data(await client.post(f"{ADMIN}/brands", headers=as_admin(), json={"id": brand_id, "name": name}), 201)["brand"]


async def edit(client, product_id, status=200, **changes):
    return data(await client.patch(f"{ADMIN}/products/{product_id}", headers=as_admin(), json=changes), status)


async def test_empty_fields_are_left_out(client, cache, product):
    shop = data(await client.get("/api/v1/products"))["products"]
    admin = data(await client.get(f"{ADMIN}/products", headers=as_admin()))["products"]
    for piece in shop + admin:
        assert not NEW & set(piece)
        assert all("footWidthMm" not in size and None not in size.values() for size in piece["sizes"])


async def test_new_fields_are_saved_shown_and_cleared(client, cache, product):
    await brand(client)
    await client.get("/api/v1/products/halo-bomber")  # Now cached
    await edit(client, "halo-bomber", tolerance={"chest": 1.5}, stretchPercent={"across": 4}, brandId="rackfit")
    piece = data(await client.get("/api/v1/products/halo-bomber"))
    assert piece["tolerance"] == {"chest": 1.5} and piece["stretchPercent"] == {"across": 4}
    assert piece["brand"] == {"id": "rackfit", "name": "RackFit"} and piece["stretch"] == "none"

    renamed = await edit(client, "halo-bomber", name="Halo")  # Another change leaves them alone
    assert renamed["tolerance"] == {"chest": 1.5}
    cleared = await edit(client, "halo-bomber", tolerance=None, stretchPercent=None, brandId=None)
    assert not NEW & set(cleared)
    assert not NEW & set(data(await client.get("/api/v1/products/halo-bomber")))


async def test_shoes_have_a_toe_and_a_width(client, cache, product):
    sizes = [{**s, "footWidthMm": 96} for s in shoe_input()["sizes"]]
    saved = await edit(client, "cloud-runner", toeShape="round", sizes=sizes, stretch="low", stretchPercent={"across": 4, "along": 0})
    assert saved["toeShape"] == "round" and saved["sizes"][0]["footWidthMm"] == 96
    assert saved["stretchPercent"] == {"across": 4, "along": 0}


@pytest.mark.parametrize("changes", [
    {"tolerance": {"chest": 0}}, {"tolerance": {"chest": 11}}, {"tolerance": {"knee": 1}},
    {"stretchPercent": {"across": 201}}, {"stretchPercent": {"along": 3}}, {"stretch": None, "stretchPercent": {"across": 4}},
    {"toeShape": "round"}, {"sizes": [{**s, "footWidthMm": 96} for s in product_input()["sizes"]]}, {"brandId": "nobody"},
])
async def test_wrong_values_are_refused(client, redis_cache, product, changes):
    errors = (await edit(client, "halo-bomber", 422, **changes))["errors"]
    assert errors and errors[0]["message"]


async def test_the_stretch_word_cannot_be_taken_from_under_a_percentage(client, redis_cache, product):
    await edit(client, "halo-bomber", stretchPercent={"across": 4})
    await edit(client, "halo-bomber", 422, stretch=None)


async def test_an_import_keeps_what_it_does_not_know(client, redis_cache, product):
    await brand(client)
    await edit(client, "halo-bomber", tolerance={"chest": 1.5}, stretchPercent={"across": 4}, brandId="rackfit")
    url = f"{ADMIN}/products/import"
    data(await client.post(url, headers=as_admin(), json={"products": [product_input()]}))
    piece = data(await client.get("/api/v1/products/halo-bomber"))
    assert piece["tolerance"] == {"chest": 1.5} and piece["stretchPercent"] == {"across": 4} and piece["brand"]["id"] == "rackfit"
    clash = await client.post(url, headers=as_admin(), json={"products": [product_input(stretch=None, name="Other")]})
    assert clash.status_code == 422 and "stretchPercent" in clash.text
    data(await client.post(url, headers=as_admin(), json={"products": [product_input(tolerance=None)]}))
    piece = data(await client.get("/api/v1/products/halo-bomber"))
    assert "tolerance" not in piece and piece["name"] == "Halo Bomber"
    wrong = await client.post(url, headers=as_admin(), json={"products": [product_input(brandId="nobody")]})
    assert data(wrong, 422)["errors"][0]["field"] == "brandId"


# ─── Brands ─────────────────────────────────────────────────────────────────────

TOPS = {"category": "tops", "cut": "woman", "sizes": [
    {"label": "S", "body": {"chest": {"min": 82, "max": 88}}}, {"label": "M", "body": {"chest": {"min": 88, "max": 94}}}]}
SHOES = {"category": "shoes", "cut": "unisex", "sizes": [{"label": "42", "footLengthMm": 268, "footWidthMm": 101}]}


async def put_chart(client, chart, status=200):
    return data(await client.put(f"{ADMIN}/brands/rackfit/sizes", headers=as_admin(), json=chart), status)


async def test_a_brand_and_its_charts(client, cache, product):
    assert (await client.get("/api/v1/brands/rackfit")).status_code == 404  # Remembered as missing
    await brand(client)
    assert data(await client.get("/api/v1/brands/rackfit"))["brand"]["charts"] == []
    await put_chart(client, SHOES)
    await put_chart(client, TOPS)
    reply = await client.get("/api/v1/brands/rackfit")
    assert data(reply) == {"brand": {"id": "rackfit", "name": "RackFit", "charts": [TOPS, SHOES]}}
    again = await client.get("/api/v1/brands/rackfit", headers={"If-None-Match": reply.headers["etag"]})
    assert again.status_code == 304

    shorter = {**TOPS, "sizes": [TOPS["sizes"][1], TOPS["sizes"][0]]}  # Replaced whole, in the order sent
    await put_chart(client, shorter)
    assert data(await client.get("/api/v1/brands/rackfit"))["brand"]["charts"] == [shorter, SHOES]
    assert (await put_chart(client, {**TOPS, "sizes": []}))["brand"]["charts"] == [SHOES]


async def test_renaming_and_deleting_a_brand(client, cache, product):
    await brand(client)
    assert data(await client.post(f"{ADMIN}/brands", headers=as_admin(), json={"id": "rackfit", "name": "X"}), 409)["code"] == "BRAND_EXISTS"
    await put_chart(client, TOPS)
    await edit(client, "halo-bomber", brandId="rackfit")
    await client.get("/api/v1/products")
    await client.get("/api/v1/products/halo-bomber")
    data(await client.patch(f"{ADMIN}/brands/rackfit", headers=as_admin(), json={"name": "RackFit Studio"}))
    assert data(await client.get("/api/v1/products/halo-bomber"))["brand"]["name"] == "RackFit Studio"
    names = {p["id"]: p.get("brand", {}).get("name") for p in data(await client.get("/api/v1/products"))["products"]}
    assert names["halo-bomber"] == "RackFit Studio"
    listed = data(await client.get(f"{ADMIN}/brands", headers=as_admin()))
    assert listed["total"] == 1 and listed["brands"][0]["products"] == 1

    gone = f"{ADMIN}/brands/rackfit"
    assert data(await client.delete(gone, headers=as_admin()), 409)["code"] == "BRAND_IN_USE"
    await edit(client, "halo-bomber", brandId=None)
    data(await client.delete(gone, headers=as_admin()))
    assert (await client.get("/api/v1/brands/rackfit")).status_code == 404
    assert (await client.delete(gone, headers=as_admin())).json()["message"] == "Brand not found."


@pytest.mark.parametrize("chart", [
    {**TOPS, "cut": "child"}, {**TOPS, "category": "hats"}, {**TOPS, "sizes": TOPS["sizes"] * 2},
    {**TOPS, "sizes": [{"label": "S", "body": {"chest": {"min": 90, "max": 90}}}]},
    {**TOPS, "sizes": [{"label": "S", "body": {"thigh": {"min": 50, "max": 60}}}]},
    {**TOPS, "sizes": [{"label": "S", "footLengthMm": 268}]}, {**TOPS, "sizes": [{"label": " "}]},
])
async def test_wrong_charts_are_refused(client, redis_cache, chart):
    await brand(client)
    await put_chart(client, chart, 422)


@pytest.mark.parametrize("method,path", [
    ("GET", ""), ("POST", ""), ("PATCH", "/rackfit"), ("PUT", "/rackfit/sizes"), ("DELETE", "/rackfit")])
async def test_only_admins_change_brands(client, redis_cache, method, path):
    assert (await client.request(method, f"{ADMIN}/brands{path}", json={})).status_code == 401


# ─── The shopper's body ─────────────────────────────────────────────────────────

OLD_PAGE = {"preset": "man", "chest": 100, "waist": 84, "hip": 99, "shoulder": 46, "measured": ["chest"]}
BODY = "/api/v1/me/measurements"


async def test_the_old_page_does_not_wipe_the_new_measurements(client, redis_cache):
    sign_in(client)
    saved = data(await client.put(BODY, json=OLD_PAGE))["measurements"]
    assert saved["height"] is None and saved["foot_width"] is None
    full = {**OLD_PAGE, "height": 171.5, "inseam": 78, "foot_length": 268, "foot_width": 101,
            "measured": ["chest", "height", "foot_length"]}
    saved = data(await client.put(BODY, json=full))["measurements"]
    assert (saved["height"], saved["inseam"], saved["foot_length"], saved["foot_width"]) == (171.5, 78, 268, 101)

    after = data(await client.put(BODY, json={**OLD_PAGE, "waist": 86, "measured": []}))["measurements"]
    assert after["waist"] == 86 and after["height"] == 171.5 and after["foot_length"] == 268
    assert sorted(after["measured"]) == ["foot_length", "height"]     # Chest was sent as not measured

    cleared = data(await client.put(BODY, json={**full, "height": None}))["measurements"]
    assert cleared["height"] is None and "height" not in cleared["measured"]
    assert data(await client.get(BODY))["measurements"]["foot_width"] == 101


@pytest.mark.parametrize("wrong", [{"height": 99}, {"inseam": 121}, {"foot_length": 27}, {"foot_width": 141}, {"measured": ["knee"]}])
async def test_impossible_bodies_are_refused(client, redis_cache, wrong):
    sign_in(client)
    assert (await client.put(BODY, json={**OLD_PAGE, **wrong})).status_code == 422


async def test_importing_again_keeps_the_colours_in_order(client, redis_cache, product):
    colours = [{"id": c, "label": c, "hex": "#111111", "trimHex": "#222222"} for c in ("red", "blue", "amber", "lilac")]
    for _ in range(2):
        data(await client.post(f"{ADMIN}/products/import", headers=as_admin(), json={"products": [product_input(colorways=colours)]}))
        piece = data(await client.get("/api/v1/products/halo-bomber"))
        assert [c["id"] for c in piece["colorways"]] == ["red", "blue", "amber", "lilac"]
