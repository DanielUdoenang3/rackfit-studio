import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

from app.models.commerce import StockItem
from app.schema.product import ProductImport
from app.scripts.populate_db import populate

CATALOGUE = json.loads((Path(__file__).parent.parent / "catalogue.json").read_text(encoding="utf-8"))


def catalogue():
    return ProductImport.model_validate(CATALOGUE)


async def test_fills_the_shop_and_is_safe_to_repeat(client, redis_cache, db):
    assert (await client.get("/api/v1/products")).json()["data"]["total"] == 0  # Cached as empty
    done = await populate(db, redis_cache, catalogue(), 7, Decimal("2500"), True)
    assert (done["added"], done["priced"], done["stock_rows"], done["fee_set"]) == (39, 39, 833, True)
    shop = (await client.get("/api/v1/products")).json()["data"]
    assert shop["total"] == 39
    assert all(not p["price"]["placeholder"] and p["price"]["currency"] == "NGN" for p in shop["products"])
    assert db.scalar(select(func.sum(StockItem.quantity))) == 833 * 7

    again = await populate(db, redis_cache, catalogue(), 99, Decimal("1"), True)
    assert (again["added"], again["priced"], again["stock_rows"], again["fee_set"]) == (0, 0, 0, False)
    assert db.scalar(select(func.sum(StockItem.quantity))) == 833 * 7


async def test_sample_prices_get_no_stock(client, redis_cache, db):
    done = await populate(db, redis_cache, catalogue(), 7, Decimal("2500"), False)
    assert len(done["unpriced"]) == 39 and done["stock_rows"] == 0
