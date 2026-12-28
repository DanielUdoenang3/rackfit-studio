"""The basket a visitor filled before signing in, as the website moves it into the account."""
from sqlalchemy import select

from app.models.commerce import StockItem
from app.models.product import Product, ProductColourway
from app.services.customer import cart as cart_service
from tests.conftest import product_input, sign_in

CART = "/api/v1/cart"
BOMBER = {"product_id": "halo-bomber", "colour_id": "lilac", "size_id": "m"}


async def shopper(client, db, stock=None):
    """Signed in, with an empty cart, in a shop with real prices."""
    db.query(Product).update({"price_placeholder": False})
    if stock is not None:
        colour = db.scalar(select(ProductColourway).join(Product).where(Product.slug == "halo-bomber", ProductColourway.slug == "lilac"))
        db.add(StockItem(colourway_id=colour.id, size_id="m", quantity=stock))
    db.commit()
    sign_in(client)


def data(reply, status=200):
    assert reply.status_code == status, reply.text
    return reply.json()["data"]


async def test_a_basket_moves_in(client, redis_cache, product, db):
    await shopper(client, db, stock=10)
    assert data(await client.get(CART))["items"] == []
    cart = data(await client.post(f"{CART}/items", json={**BOMBER, "quantity": 2}))
    [line] = cart["items"]
    assert line["quantity"] == 2 and cart["subtotal"] == line["unit_price"] * 2
    whole = {"items", "count", "currency", "subtotal", "delivery_fee", "total", "can_check_out"}
    changed = data(await client.patch(f"{CART}/items/{line['id']}", json={"quantity": 3}))
    assert changed["items"][0]["quantity"] == 3                      # It sets the number
    removed = data(await client.delete(f"{CART}/items/{line['id']}"))
    assert set(cart) == set(changed) == set(removed) == whole        # Always the whole cart


async def test_not_enough_says_how_many(client, redis_cache, product, db):
    await shopper(client, db, stock=4)
    first = await client.post(f"{CART}/items", json={**BOMBER, "quantity": 9})
    [line] = data(await client.post(f"{CART}/items", json={**BOMBER, "quantity": 1}))["items"]
    second = await client.patch(f"{CART}/items/{line['id']}", json={"quantity": 9})
    for reply in (first, second):
        refused = data(reply, 409)
        assert refused["code"] == "NOT_ENOUGH" and refused["in_stock"] == 4


async def test_a_piece_that_is_gone(client, redis_cache, product, db):
    await shopper(client, db)
    reply = await client.post(f"{CART}/items", json={**BOMBER, "product_id": "gone"})
    assert data(reply, 404)["code"] == "PIECE_NOT_FOUND" and reply.json()["message"] != "Not Found"
    gone = await client.patch(f"{CART}/items/nothing", json={"quantity": 1})
    assert gone.status_code == 404 and gone.json()["message"] != "Not Found"


async def test_sixty_pieces_fit_one_after_another(client, redis_cache, db):
    from tests.conftest import _insert
    sizes = [{**product_input()["sizes"][0], "id": f"s{n}", "label": str(n)} for n in range(60)]
    item = _insert(db, product_input(sizes=sizes, defaultSizeId="s0", compareSizeIds=None, asset={"kind": "top", "finish": "nylon", "version": 1}))
    lilac = next(c for c in item.colourways if c.slug == "lilac")
    db.add_all([StockItem(colourway_id=lilac.id, size_id=f"s{n}", quantity=20) for n in range(60)])
    await shopper(client, db)
    for n in range(60):
        data(await client.post(f"{CART}/items", json={**BOMBER, "size_id": f"s{n}", "quantity": 1}))
    assert data(await client.get(CART))["count"] == 60


async def test_a_full_cart_and_too_many_are_refusals(client, redis_cache, product, db, monkeypatch):
    """The website goes on after a 409. Any other status stops the whole move."""
    await shopper(client, db, stock=100)
    monkeypatch.setattr(cart_service, "MAX_LINES", 1)
    colour = db.scalar(select(ProductColourway).join(Product).where(ProductColourway.slug == "lilac"))
    db.add(StockItem(colourway_id=colour.id, size_id="xxl", quantity=5))
    db.commit()
    data(await client.post(f"{CART}/items", json={**BOMBER, "quantity": 19}))
    assert data(await client.post(f"{CART}/items", json={**BOMBER, "size_id": "xxl"}), 409)["code"] == "CART_FULL"
    data(await client.post(f"{CART}/items", json={**BOMBER, "quantity": 1}))  # More of what is there still fits
    assert data(await client.post(f"{CART}/items", json={**BOMBER, "quantity": 1}), 409)["code"] == "TOO_MANY"
