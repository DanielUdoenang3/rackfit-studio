"""Stock, cart, checkout, Paystack, the unpaid-order worker and the admin's order tools."""
import asyncio
import hashlib
import hmac
import json
import threading
from datetime import timedelta

import httpx
import pytest
import respx
from sqlalchemy import func, select, update

from app.models.commerce import Order, StockItem
from app.services import order_wakeup, order_worker
from app.utils.background import finish_background
from app.utils.settings import settings
from tests.conftest import as_admin, new_customer, product_input, sign_in

PAYSTACK = "https://api.paystack.co"
LILAC = {"product_id": "halo-bomber", "colour_id": "lilac", "size_id": "m"}
ADDRESS = {"name": "Ada Obi", "phone": "08031234567", "street": "12 Allen Avenue", "city": "Ikeja", "state": "Lagos"}
FEE = 2500


class FakePaystack:
    """Just enough of Paystack: it remembers payments and answers about them."""

    def __init__(self, router):
        self.started, self.status, self.down = {}, {}, False
        self.amount_paid, self.currency = None, "NGN"
        router.post(f"{PAYSTACK}/transaction/initialize").mock(side_effect=self._start)
        router.get(url__startswith=f"{PAYSTACK}/transaction/verify/").mock(side_effect=self._verify)

    def _start(self, request):
        if self.down:
            raise httpx.ConnectError("down")
        assert request.headers["authorization"] == f"Bearer {settings.PAYSTACK_SECRET_KEY}"
        body = json.loads(request.content)
        assert body["reference"] not in self.started, "a reference was used twice"
        self.started[body["reference"]] = body
        return httpx.Response(200, json={"status": True, "data": {
            "authorization_url": f"https://checkout.paystack.com/{body['reference']}", "access_code": "ac", "reference": body["reference"]}})

    def transaction(self, reference):
        return {
            "id": 4099260516, "status": self.status.get(reference, "abandoned"), "reference": reference, "currency": self.currency,
            "amount": self.amount_paid if self.amount_paid is not None else self.started[reference]["amount"],
            "channel": "card", "gateway_response": "Approved", "paid_at": "2026-12-27T10:00:00.000Z",
        }

    def _verify(self, request):
        if self.down:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"status": True, "data": self.transaction(request.url.path.rsplit("/", 1)[1])})


@pytest.fixture
def paystack():
    from app.services import paystack as module
    module._http = None
    with respx.mock(assert_all_called=False) as router:
        yield FakePaystack(router)
    module._http = None


@pytest.fixture
def shop(product, paystack, db):
    """Halo Bomber at 45,000 naira with 3 in lilac M and 1 in XXL, delivery 2,500."""
    set_stock(db, m=3, xxl=1)
    real_price(db)
    from app.models.commerce import ShopSettings
    db.add(ShopSettings(id=1, delivery_fee=FEE))
    db.commit()
    return paystack


def set_stock(db, **sizes):
    from app.models.product import ProductColourway
    lilac = db.execute(select(ProductColourway).where(ProductColourway.slug == "lilac")).scalar_one()
    for size, quantity in sizes.items():
        db.add(StockItem(colourway_id=lilac.id, size_id=size, quantity=quantity))
    db.commit()


def real_price(db):
    from app.models.product import Product
    db.execute(update(Product).values(price_placeholder=False))
    db.commit()


def left(db, size="m") -> int:
    db.rollback()
    return db.execute(select(StockItem.quantity).where(StockItem.size_id == size)).scalar_one()


async def add(client, **changes):
    return await client.post("/api/v1/cart/items", json={**LILAC, **changes})


async def check_out(client, quantity=1, **changes):
    await add(client, quantity=quantity)
    return await client.post("/api/v1/orders", json={"address": ADDRESS, **changes})


async def ordered(client, quantity=1) -> tuple:
    data = (await check_out(client, quantity)).json()["data"]
    return data["order"], data["payment"]["reference"]


async def verify(client, reference):
    return await client.post("/api/v1/payments/verify", json={"reference": reference})


async def webhook(client, event, secret=None, **headers):
    body = json.dumps(event).encode()
    signature = hmac.new((secret or settings.PAYSTACK_SECRET_KEY).encode(), body, hashlib.sha512).hexdigest()
    return await client.post("/api/v1/webhooks/paystack", content=body, headers={"x-paystack-signature": signature, **headers})


async def paid_order(client, shop, quantity=1) -> dict:
    order, reference = await ordered(client, quantity)
    shop.status[reference] = "success"
    return (await verify(client, reference)).json()["data"]["order"]


async def admin(client, order_id, **body):
    return await client.patch(f"/api/v1/admin/orders/{order_id}", json=body, headers=as_admin())


def code(response):
    return response.json()["data"].get("code")


async def mails(outbox) -> list:
    await finish_background()
    return [m["subject"] for m in outbox]


# ─── Stock ──────────────────────────────────────────────────────────────────────

async def test_admin_sets_and_adjusts_stock_and_the_shop_shows_it(client, cache, product):
    headers = as_admin()
    url = "/api/v1/admin/products/halo-bomber/stock"
    before = (await client.get("/api/v1/products/halo-bomber")).json()["data"]["stock"]
    assert before == {"lilac": {"m": 0, "xxl": 0}, "black": {"m": 0, "xxl": 0}}

    items = [{"colour_id": "lilac", "size_id": "m", "quantity": 5}, {"colour_id": "black", "size_id": "xxl", "quantity": 2}]
    data = (await client.put(url, json={"items": items}, headers=headers)).json()["data"]
    assert data["total"] == 7 and data["stock"]["lilac"] == {"m": 5, "xxl": 0}
    adjusted = await client.post(f"{url}/adjust", json={"colour_id": "lilac", "size_id": "m", "change": -2}, headers=headers)
    assert adjusted.json()["data"]["stock"]["lilac"]["m"] == 3
    too_many = await client.post(f"{url}/adjust", json={"colour_id": "lilac", "size_id": "m", "change": -4}, headers=headers)
    assert too_many.status_code == 400
    unknown = await client.put(url, json={"items": [{"colour_id": "lilac", "size_id": "s", "quantity": 1}]}, headers=headers)
    assert unknown.status_code == 400

    assert (await client.get("/api/v1/products/halo-bomber")).json()["data"]["stock"]["lilac"]["m"] == 3  # Not the cached copy
    low = (await client.get("/api/v1/admin/stock/low?at_most=2", headers=headers)).json()["data"]["items"]
    assert set(low[0]) == {"product_id", "product_name", "colour_id", "colour_label", "size_id", "size_label", "quantity"}
    assert low[0]["quantity"] == 0 and {i["quantity"] for i in low} == {0, 2}


# ─── Cart ───────────────────────────────────────────────────────────────────────

async def test_cart_adds_changes_and_totals(client, redis_cache, shop):
    sign_in(client)
    cart = (await add(client)).json()["data"]
    assert (cart["subtotal"], cart["delivery_fee"], cart["total"], cart["can_check_out"]) == (45000, FEE, 47500, True)
    cart = (await add(client, quantity=2)).json()["data"]
    assert cart["count"] == 3 and len(cart["items"]) == 1 and cart["subtotal"] == 135000

    over = await add(client)
    assert over.status_code == 409 and over.json()["data"] == {"code": "NOT_ENOUGH", "in_stock": 3}
    item = cart["items"][0]["id"]
    assert (await client.patch(f"/api/v1/cart/items/{item}", json={"quantity": 4})).status_code == 409
    assert (await client.patch(f"/api/v1/cart/items/{item}", json={"quantity": 0})).status_code == 422
    assert (await client.patch(f"/api/v1/cart/items/{item}", json={"quantity": 1})).json()["data"]["count"] == 1

    sign_in(client)  # Somebody else's cart
    assert (await client.get("/api/v1/cart")).json()["data"]["items"] == []
    assert (await client.delete(f"/api/v1/cart/items/{item}")).status_code == 404


@pytest.mark.parametrize("piece, expected", [
    ({"colour_id": "black"}, "UNAVAILABLE"), ({"product_id": "cloud-runner", "colour_id": "white", "size_id": "eu-42"}, "SOLD_OUT"),
    ({"size_id": "s"}, "PIECE_NOT_FOUND"), ({"product_id": "nope"}, "PIECE_NOT_FOUND"),
])
async def test_what_cannot_be_added(client, redis_cache, shop, piece, expected):
    sign_in(client)
    assert code(await add(client, **piece)) == expected


async def test_a_dollar_price_is_never_charged_as_naira(client, redis_cache, shop, db):
    from app.models.product import Product
    sign_in(client)
    await add(client)
    db.execute(update(Product).values(currency="USD", price_amount=148))
    db.commit()
    assert code(await add(client)) == "NOT_PRICED"
    cart = (await client.get("/api/v1/cart")).json()["data"]
    assert cart["items"][0]["problem"]["code"] == "NOT_PRICED" and cart["can_check_out"] is False
    assert code(await client.post("/api/v1/orders", json={"address": ADDRESS})) == "CART_CHANGED"


async def test_a_sample_price_cannot_be_bought(client, redis_cache, shop):
    sign_in(client)
    await add(client)
    url = "/api/v1/admin/products/halo-bomber"
    await client.patch(url, headers=as_admin(), json={"price": {"amount": 37000, "currency": "NGN", "placeholder": True}})
    assert code(await add(client)) == "NOT_PRICED"
    assert code(await client.post("/api/v1/orders", json={"address": ADDRESS})) == "CART_CHANGED"
    await client.patch(url, headers=as_admin(), json={"price": {"amount": 37000, "currency": "NGN", "placeholder": False}})
    assert (await add(client)).status_code == 200


async def test_importing_again_keeps_real_prices_and_stock(client, redis_cache, shop, db):
    headers = as_admin()
    sample = product_input()                                    # The catalogue's price is a sample
    again = await client.post("/api/v1/admin/products/import", json={"products": [sample]}, headers=headers)
    assert again.json()["data"]["prices_kept"] == ["halo-bomber"]
    piece = (await client.get("/api/v1/products/halo-bomber")).json()["data"]
    assert piece["price"]["placeholder"] is False and piece["stock"]["lilac"]["m"] == 3
    sample["price"] = {"amount": 50000, "currency": "NGN", "placeholder": False}   # A real one does replace it
    changed = await client.post("/api/v1/admin/products/import", json={"products": [sample]}, headers=headers)
    assert changed.json()["data"]["prices_kept"] == []
    assert (await client.get("/api/v1/products/halo-bomber")).json()["data"]["price"]["amount"] == 50000


# ─── Checkout ───────────────────────────────────────────────────────────────────

async def test_buying_from_cart_to_paid(client, cache, shop, db, outbox):
    sign_in(client, email="ada@example.com")
    response = await check_out(client, 2, expected_total=92500)
    assert response.status_code == 201
    data = response.json()["data"]
    order, reference = data["order"], data["payment"]["reference"]
    assert order["status"] == "processing" and order["is_paid"] is False and order["total"] == 92500
    assert data["payment"]["authorization_url"].startswith("https://checkout.paystack.com/")

    sent = shop.started[reference]
    assert sent["amount"] == 9250000 and sent["currency"] == "NGN" and sent["email"] == "ada@example.com"   # Kobo
    assert sent["callback_url"] == "http://localhost:3000/payment/verify"

    assert left(db) == 1                                                       # Set aside at once
    assert (await client.get("/api/v1/products/halo-bomber")).json()["data"]["stock"]["lilac"]["m"] == 1
    assert (await client.get("/api/v1/cart")).json()["data"]["items"] == []
    assert await mails(outbox) == []                                           # Not paid: no email

    waiting = (await verify(client, reference)).json()["data"]
    assert waiting["payment_status"] == "pending" and await mails(outbox) == []

    shop.status[reference] = "success"
    done = (await verify(client, reference)).json()["data"]
    assert done["payment_status"] == "success" and done["order"]["status"] == "paid" and done["order"]["is_paid"]
    await verify(client, reference)                                            # Asking again changes nothing
    assert await mails(outbox) == [f"Order {order['order_number']} confirmed"]
    html = outbox[0]["html"]
    assert "₦92,500<" in html and "Halo Bomber" in html and "12 Allen Avenue" in html and order["id"] in html
    plain = outbox[0]["text"]
    assert "Total you paid: ₦92,500" in plain and "+234 803 123 4567" in plain and "<" not in plain
    assert (await client.get("/api/v1/me")).json()["data"]["default_address"]["city"] == "Ikeja"
    assert left(db) == 1


async def test_later_changes_never_alter_an_order(client, redis_cache, shop):
    sign_in(client)
    order, _ = await ordered(client)
    await client.patch("/api/v1/admin/products/halo-bomber", headers=as_admin(),
                       json={"name": "New Name", "price": {"amount": 1, "currency": "NGN", "placeholder": False}})
    same = (await client.get(f"/api/v1/orders/{order['id']}")).json()["data"]
    assert same["items"][0]["product_name"] == "Halo Bomber" and same["total"] == 47500


async def test_checkout_refusals(client, redis_cache, shop, db):
    sign_in(client)
    assert code(await client.post("/api/v1/orders", json={"address": ADDRESS})) == "CART_EMPTY"
    moved = await check_out(client, expected_total=1)
    assert code(moved) == "PRICE_CHANGED" and moved.json()["data"]["total"] == 47500
    db.execute(update(StockItem).values(quantity=0))
    db.commit()
    gone = await client.post("/api/v1/orders", json={"address": ADDRESS})
    assert code(gone) == "CART_CHANGED" and gone.json()["data"]["items"][0]["problem"]["code"] == "SOLD_OUT"
    bad = await client.post("/api/v1/orders", json={"address": {**ADDRESS, "phone": "123"}})
    assert bad.status_code == 422
    assert db.execute(select(func.count()).select_from(Order)).scalar_one() == 0
    assert len((await client.get("/api/v1/cart")).json()["data"]["items"]) == 1   # The cart survives a refusal


async def test_checkout_waits_for_a_delivery_fee_and_a_paystack_key(client, redis_cache, product, paystack, db, monkeypatch):
    set_stock(db, m=3)
    real_price(db)
    sign_in(client)
    assert code(await check_out(client)) == "CHECKOUT_CLOSED"
    assert left(db) == 3
    saved = await client.patch("/api/v1/admin/settings", json={"delivery_fee": 0}, headers=as_admin())
    assert saved.json()["data"]["delivery_fee"] == 0 and saved.json()["data"]["connected"]["paystack"] is True
    assert "sk_test" not in saved.text
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", "")
    assert code(await client.post("/api/v1/orders", json={"address": ADDRESS})) == "PAYMENTS_NOT_CONFIGURED"
    monkeypatch.undo()
    assert (await client.post("/api/v1/orders", json={"address": ADDRESS})).json()["data"]["order"]["total"] == 45000


async def test_the_same_key_makes_one_order(client, redis_cache, shop, db):
    sign_in(client)
    await add(client)
    body = {"address": ADDRESS, "idempotency_key": "checkout-000000001"}
    first, second = await asyncio.gather(*(client.post("/api/v1/orders", json=body) for _ in range(2)))
    assert first.json()["data"]["order"]["id"] == second.json()["data"]["order"]["id"]
    assert left(db) == 2


async def test_the_last_one_is_sold_once(shop, db):
    """Real threads with real transactions: ten people check out the only XXL at the same moment."""
    from fastapi import HTTPException

    from app.models.commerce import CartItem
    from app.models.customer import Customer
    from app.schema.commerce import CreateOrder
    from app.services.orders import _place
    from app.utils.database import SessionLocal

    lilac = db.execute(select(StockItem.colourway_id).where(StockItem.size_id == "xxl")).scalar_one()
    buyers = [new_customer() for _ in range(10)]
    for buyer in buyers:
        db.add(CartItem(customer_id=buyer, colourway_id=lilac, size_id="xxl", quantity=1))
    db.commit()
    results, gate = [], threading.Barrier(10)

    def buy(buyer):
        with SessionLocal() as session:
            customer = session.get(Customer, buyer)
            gate.wait()
            try:
                _place(session, customer, CreateOrder(address=ADDRESS))
                results.append("bought")
            except HTTPException as error:
                results.append(error.detail["data"]["code"])

    threads = [threading.Thread(target=buy, args=(b,)) for b in buyers]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert results.count("bought") == 1 and len(results) == 10
    assert set(results) <= {"bought", "SOLD_OUT", "CART_CHANGED"}
    assert left(db, "xxl") == 0


# ─── Paying ─────────────────────────────────────────────────────────────────────

async def test_webhook_marks_paid_once_with_one_email(client, cache, shop, outbox, db):
    sign_in(client)
    order, reference = await ordered(client)
    shop.status[reference] = "success"
    event = {"event": "charge.success", "data": shop.transaction(reference)}

    assert (await webhook(client, event, secret="sk_test_wrong")).status_code == 401
    assert (await client.post("/api/v1/webhooks/paystack", json=event)).status_code == 401
    db.rollback()
    assert db.execute(select(Order.status)).scalar_one() == "processing"

    client.cookies.clear()  # Paystack is not signed in
    results = await asyncio.gather(*(webhook(client, event) for _ in range(4)))
    assert {r.status_code for r in results} == {200}
    db.rollback()
    assert db.execute(select(Order.status)).scalar_one() == "paid"
    assert await mails(outbox) == [f"Order {order['order_number']} confirmed"]
    for other in ({"event": "transfer.success", "data": {}}, {"event": "charge.success", "data": {"reference": "nope", "status": "success"}}):
        assert (await webhook(client, other)).status_code == 200  # Acknowledged, so not sent for ever


@pytest.mark.parametrize("amount, currency", [(100, "NGN"), (4750000, "GHS")])
async def test_the_wrong_amount_is_not_paid(client, redis_cache, shop, outbox, amount, currency):
    sign_in(client)
    order, reference = await ordered(client)
    shop.status[reference], shop.amount_paid, shop.currency = "success", amount, currency
    data = (await verify(client, reference)).json()
    assert data["data"]["order"]["status"] == "processing" and "problem" in data["message"]
    assert await mails(outbox) == []
    listed = (await client.get("/api/v1/admin/orders?needs_attention=true", headers=as_admin())).json()["data"]["orders"]
    assert listed[0]["id"] == order["id"] and "was due" in listed[0]["attention"]


async def test_paystack_down_keeps_the_order_and_paying_later_works(client, redis_cache, shop, outbox):
    sign_in(client)
    shop.down = True
    response = await check_out(client)
    data = response.json()["data"]
    assert response.status_code == 201 and data["payment"] is None
    url = f"/api/v1/orders/{data['order']['id']}/pay"
    assert code(await client.post(url)) == "PAYSTACK_UNAVAILABLE"
    shop.down = False
    first = (await client.post(url)).json()["data"]["payment"]
    assert (await client.post(url)).json()["data"]["payment"] == first      # The same page while it is still good
    shop.status[first["reference"]] = "failed"
    assert (await verify(client, first["reference"])).json()["data"]["payment_status"] == "failed"
    second = (await client.post(url)).json()["data"]["payment"]
    assert second["reference"] != first["reference"]                        # A failed one is never used again
    shop.status[second["reference"]] = "success"
    assert code(await client.post(url)) == "ALREADY_PAID"                   # It asked Paystack first
    assert len(await mails(outbox)) == 1


async def test_paid_twice_is_flagged(client, redis_cache, shop, outbox, db):
    sign_in(client)
    order, first = await ordered(client)
    shop.status[first] = "failed"
    await verify(client, first)
    second = (await client.post(f"/api/v1/orders/{order['id']}/pay")).json()["data"]["payment"]["reference"]
    shop.status.update({first: "success", second: "success"})
    await verify(client, second)
    await webhook(client, {"event": "charge.success", "data": shop.transaction(first)})
    detail = (await client.get(f"/api/v1/admin/orders/{order['id']}", headers=as_admin())).json()["data"]
    assert detail["status"] == "paid" and detail["attention"] == f"Paid twice. Refund the second payment, reference {first}."
    assert len(await mails(outbox)) == 1


async def test_orders_are_private(client, redis_cache, shop):
    sign_in(client)
    order, reference = await ordered(client)
    sign_in(client)
    assert (await client.get(f"/api/v1/orders/{order['id']}")).status_code == 404
    assert (await client.post(f"/api/v1/orders/{order['id']}/pay")).status_code == 404
    assert (await client.post(f"/api/v1/orders/{order['id']}/cancel")).status_code == 404
    assert (await verify(client, reference)).status_code == 404
    assert (await client.get("/api/v1/orders")).json()["data"]["orders"] == []


# ─── Orders nobody pays for ─────────────────────────────────────────────────────

def end_hold(db):
    db.execute(update(Order).values(hold_expires_at=func.now() - timedelta(seconds=1)))
    db.commit()


async def test_an_unpaid_order_is_cancelled_and_its_stock_returns(client, cache, shop, db, outbox):
    sign_in(client)
    order, _ = await ordered(client, 2)
    assert 3500 < await order_worker.run_once() <= 3601    # Nothing due: sleep until the hold ends
    assert left(db) == 1
    end_hold(db)
    assert await order_worker.run_once() is None           # Nothing left: sleep until an order is placed
    assert left(db) == 3
    after = (await client.get(f"/api/v1/orders/{order['id']}")).json()["data"]
    assert after["status"] == "cancelled" and after["cancel_reason"] == "unpaid"
    assert (await client.get("/api/v1/products/halo-bomber")).json()["data"]["stock"]["lilac"]["m"] == 3
    assert code(await client.post(f"/api/v1/orders/{order['id']}/pay")) == "ORDER_CANCELLED"
    assert await mails(outbox) == []


async def test_the_worker_finds_a_payment_whose_webhook_was_lost(client, redis_cache, shop, db, outbox):
    sign_in(client)
    order, reference = await ordered(client)
    shop.status[reference] = "success"
    end_hold(db)
    await order_worker.run_once()
    assert (await client.get(f"/api/v1/orders/{order['id']}")).json()["data"]["status"] == "paid"
    assert left(db) == 2 and len(await mails(outbox)) == 1


@pytest.mark.parametrize("trouble", ["down", "pending"])
async def test_the_worker_never_cancels_when_it_cannot_be_sure(client, redis_cache, shop, db, trouble):
    sign_in(client)
    _, reference = await ordered(client)
    shop.status[reference] = trouble
    shop.down = trouble == "down"
    end_hold(db)
    assert 280 < await order_worker.run_once() <= 301      # Ask again in five minutes
    db.rollback()
    assert db.execute(select(Order.status)).scalar_one() == "processing"


async def test_paying_after_the_hold_ended(client, redis_cache, shop, db, outbox):
    """Honoured when the pieces are still there, flagged for a refund when they are not."""
    sign_in(client)
    order, reference = await ordered(client, 2)
    end_hold(db)
    await order_worker.run_once()
    shop.status[reference] = "success"
    assert (await verify(client, reference)).json()["data"]["order"]["status"] == "paid"
    assert left(db) == 1

    late, reference = await ordered(client)
    end_hold(db)
    await order_worker.run_once()
    db.execute(update(StockItem).values(quantity=0))
    db.commit()
    shop.status[reference] = "success"
    assert (await verify(client, reference)).json()["data"]["order"]["status"] == "cancelled"
    detail = (await client.get(f"/api/v1/admin/orders/{late['id']}", headers=as_admin())).json()["data"]
    assert "sold out" in detail["attention"]
    assert len(await mails(outbox)) == 1
    refund = await client.post(f"/api/v1/admin/orders/{late['id']}/refund", json={"note": "Sent back in Paystack"}, headers=as_admin())
    assert refund.status_code == 200 and refund.json()["data"]["attention"] is None


async def test_the_order_worker_sleeps_without_queries(client, redis_cache, shop, db, monkeypatch):
    from sqlalchemy import event

    from app.utils.database import engine
    order_wakeup.reset()
    queries = []

    def listener(*args):
        queries.append(1)

    event.listen(engine, "before_cursor_execute", listener)
    task = asyncio.create_task(order_worker.close_unpaid_orders())
    try:
        await asyncio.sleep(0.3)
        queries.clear()
        await asyncio.sleep(0.5)
        assert queries == []                       # Idle: the database can sleep too
        sign_in(client)
        await ordered(client)
        await asyncio.sleep(0.3)
        queries.clear()
        await asyncio.sleep(0.5)
        assert queries == []                       # Now waiting for the hold to end
    finally:
        task.cancel()
        event.remove(engine, "before_cursor_execute", listener)
        order_wakeup.reset()


async def test_customer_cancels_only_before_paying(client, redis_cache, shop, db, outbox):
    sign_in(client)
    order, _ = await ordered(client, 3)
    assert left(db) == 0
    assert (await client.post(f"/api/v1/orders/{order['id']}/cancel")).json()["data"]["status"] == "cancelled"
    assert (await client.post(f"/api/v1/orders/{order['id']}/cancel")).status_code == 409
    assert left(db) == 3                           # Returned once
    paid = await paid_order(client, shop)
    assert code(await client.post(f"/api/v1/orders/{paid['id']}/cancel")) == "CANNOT_CANCEL"


# ─── Admin ──────────────────────────────────────────────────────────────────────

async def test_admin_ships_and_delivers(client, redis_cache, shop, outbox):
    sign_in(client, email="ada@example.com")
    order = await paid_order(client, shop)
    assert (await admin(client, order["id"], status="delivered")).status_code == 409   # Not shipped yet
    shipped = (await admin(client, order["id"], status="shipped", admin_note="GIG 123")).json()["data"]
    assert shipped["shipped_at"] and shipped["next_statuses"] == ["delivered", "cancelled"]
    await admin(client, order["id"], status="delivered")
    await admin(client, order["id"], status="delivered")                               # A double click
    number = order["order_number"]
    assert await mails(outbox) == [f"Order {number} confirmed", f"Order {number} delivered"]
    mine = await client.get(f"/api/v1/orders/{order['id']}")
    assert mine.json()["data"]["status"] == "delivered" and "GIG 123" not in mine.text
    assert (await admin(client, order["id"], status="cancelled")).status_code == 409


async def test_admin_cannot_mark_paid_or_ship_unpaid(client, redis_cache, shop, outbox):
    sign_in(client)
    order, _ = await ordered(client)
    assert (await admin(client, order["id"], status="paid")).status_code == 422
    assert code(await admin(client, order["id"], status="shipped")) == "WRONG_STATUS"
    assert (await client.post(f"/api/v1/admin/orders/{order['id']}/refund", json={"note": "test"}, headers=as_admin())).status_code == 409
    assert await mails(outbox) == []


async def test_cancel_and_refund_a_paid_order(client, redis_cache, shop, db):
    sign_in(client)
    order = await paid_order(client, shop, 2)
    assert left(db) == 1
    cancelled = (await admin(client, order["id"], status="cancelled")).json()["data"]
    assert left(db) == 3 and "Refund" in cancelled["attention"]
    url = f"/api/v1/admin/orders/{order['id']}/refund"
    assert (await client.post(url, json={"note": "too much", "amount": 999999}, headers=as_admin())).status_code == 409
    done = (await client.post(url, json={"note": "Refunded in Paystack"}, headers=as_admin())).json()["data"]
    assert done["refunded"] and done["refund_amount"] == 92500 and done["attention"] is None
    assert (await client.post(url, json={"note": "again"}, headers=as_admin())).status_code == 409


async def test_a_shipped_order_is_not_restocked_unless_asked(client, redis_cache, shop, db):
    sign_in(client)
    first, second = await paid_order(client, shop), await paid_order(client, shop)
    for order, restock, expected in ((first, None, 1), (second, True, 2)):
        await admin(client, order["id"], status="shipped")
        await admin(client, order["id"], status="cancelled", restock=restock)
        assert left(db) == expected


async def test_admin_lists_orders_and_customers(client, redis_cache, shop):
    sign_in(client, email="ada@example.com")
    paid = await paid_order(client, shop)
    await ordered(client)
    headers = as_admin()
    data = (await client.get("/api/v1/admin/orders", headers=headers)).json()["data"]
    assert data["counts"] == {"processing": 1, "paid": 1, "shipped": 0, "delivered": 0, "cancelled": 0}
    for query in (f"search={paid['order_number'][-6:].lower()}&status=paid", "search=ADA@&status=paid"):
        found = (await client.get(f"/api/v1/admin/orders?{query}", headers=headers)).json()["data"]["orders"]
        assert [o["id"] for o in found] == [paid["id"]]
    assert (await client.get("/api/v1/admin/orders?search=%25", headers=headers)).json()["data"]["orders"] == []  # Not a wildcard
    assert (await client.get("/api/v1/admin/orders?status=lost", headers=headers)).status_code == 400
    customer = (await client.get("/api/v1/admin/customers?search=ada", headers=headers)).json()["data"]["customers"][0]
    assert customer["paid_orders"] == 1 and customer["total_spent"] == 47500 and "password" not in str(customer)


async def test_a_deleted_product_leaves_its_orders(client, redis_cache, shop, monkeypatch):
    from app.services.admin import product as admin_product

    async def nothing(*args):
        return None
    monkeypatch.setattr(admin_product.storage, "delete_image", nothing)
    sign_in(client)
    order = await paid_order(client, shop)
    assert (await client.delete("/api/v1/admin/products/halo-bomber", headers=as_admin())).status_code == 200
    assert (await client.get(f"/api/v1/orders/{order['id']}")).json()["data"]["items"][0]["product_name"] == "Halo Bomber"
    assert (await admin(client, order["id"], status="cancelled")).status_code == 200


async def test_names_in_emails_are_escaped(client, redis_cache, shop, outbox):
    sign_in(client, name="<b>Ada</b> Obi")
    await paid_order(client, shop)
    await finish_background()
    assert "<b>Ada" not in outbox[0]["html"] and "&lt;b&gt;Ada" in outbox[0]["html"]


def test_wrong_paystack_key_is_caught_at_startup():
    from pydantic import ValidationError

    from app.utils.settings import Settings
    with pytest.raises(ValidationError, match="secret key"):
        Settings(PAYSTACK_SECRET_KEY="pk_test_public")
