"""
Fills the shop straight into the database in DATABASE_URL (.env): pieces, prices, stock and delivery fee.
It needs no admin password and does not go through the live API.

    python -m app.scripts.populate_db catalogue.json --stock 10 --delivery-fee 2500 --use-catalogue-prices

Safe to run again: pieces that are there, real prices, pieces with any stock and a delivery fee that is
already set are all left as they are. Without --use-catalogue-prices, pieces that still have a sample price
get no stock, so nothing can be sold at a sample price.
"""
import argparse
import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import selectinload

from app.models.commerce import ShopSettings, StockItem
from app.models.product import Product, ProductColourway
from app.schema.product import ProductImport
from app.services.admin.product import import_products
from app.services.product import invalidate_catalogue
from app.utils.cache import close_cache, init_cache
from app.utils.database import SessionLocal, engine


async def populate(db, cache, catalogue: ProductImport, stock: int, delivery_fee: Decimal, use_prices: bool) -> dict:
    wanted = {p.id: p for p in catalogue.products}
    known = set(db.execute(select(Product.slug).where(Product.slug.in_(wanted))).scalars())
    missing = [p for slug, p in wanted.items() if slug not in known]
    if missing:
        await import_products(ProductImport(products=missing), db, cache)

    products = db.execute(
        select(Product).where(Product.slug.in_(wanted))
        .options(selectinload(Product.colourways).selectinload(ProductColourway.stock_items))
        .execution_options(populate_existing=True)
    ).scalars().all()
    priced, unpriced, rows, stocked = 0, [], [], 0
    for product in products:
        if product.price_placeholder or product.currency != "NGN":
            price = wanted[product.slug].price
            if not use_prices or price.currency != "NGN" or price.amount <= 0:
                unpriced.append(product.slug)
                continue
            product.price_amount, product.currency, product.price_placeholder = price.amount, "NGN", False
            priced += 1
        if any(item.quantity for colour in product.colourways for item in colour.stock_items):
            continue
        stocked += 1
        rows += [{"colourway_id": colour.id, "size_id": size["id"], "quantity": stock}
                 for colour in product.colourways for size in product.sizes]
    db.flush()
    if rows:
        added = insert(StockItem).values(rows)  # One statement: the database may be far away
        db.execute(added.on_conflict_do_update(
            constraint="uq_stock_items_variant", set_={"quantity": added.excluded.quantity}))

    row = db.get(ShopSettings, 1, populate_existing=True)
    fee_set = row is None or row.delivery_fee is None
    if fee_set:
        change = insert(ShopSettings).values(id=1, delivery_fee=delivery_fee)
        db.execute(change.on_conflict_do_update(index_elements=["id"], set_={"delivery_fee": delivery_fee}))
    db.commit()
    await invalidate_catalogue(cache, *wanted)
    return {"added": len(missing), "in_database": len(products), "priced": priced, "unpriced": unpriced,
            "stocked": stocked, "stock_rows": len(rows), "fee_set": fee_set}


async def run(args) -> int:
    raw = json.loads(args.catalogue.read_text(encoding="utf-8"))
    try:
        catalogue = ProductImport.model_validate(raw if isinstance(raw, dict) else {"products": raw})
    except ValidationError as error:
        for problem in error.errors():
            print(f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}", file=sys.stderr)
        print("Nothing was saved.", file=sys.stderr)
        return 1

    print(f"Database: {engine.url.database} on {engine.url.host or 'this computer'}")
    if input("Fill this database? Type yes: ").strip().lower() != "yes":
        print("Nothing was saved.")
        return 1

    try:
        cache = await init_cache()
        with SessionLocal() as db:
            done = await populate(db, cache, catalogue, args.stock, args.delivery_fee, args.use_catalogue_prices)
    except OperationalError as error:
        print(f"Could not use the database: {error.orig}\nRun the same command again.", file=sys.stderr)
        return 1
    except ProgrammingError as error:
        print(f"The tables are not ready: {error.orig}\nRun: alembic upgrade head", file=sys.stderr)
        return 1
    finally:
        await close_cache()

    print(f"Pieces added:       {done['added']} ({done['in_database']} of {len(catalogue.products)} are in the database)")
    print(f"Prices made real:   {done['priced']}")
    print(f"Pieces given stock: {done['stocked']} ({done['stock_rows']} colour and size counts)")
    print("Delivery fee:       " + ("set" if done["fee_set"] else "already set, left as it was"))
    if done["unpriced"]:
        print("Still at a sample price, so left without stock:", ", ".join(done["unpriced"]))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Fill the shop directly in the database.")
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("--stock", type=int, required=True, help="How many of every colour in every size")
    parser.add_argument("--delivery-fee", type=Decimal, required=True, help="In naira, 0 for free delivery")
    parser.add_argument("--use-catalogue-prices", action="store_true", help="Sell at the prices in the catalogue file")
    args = parser.parse_args()
    if args.stock < 0 or args.delivery_fee < 0:
        parser.error("--stock and --delivery-fee cannot be negative")
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
