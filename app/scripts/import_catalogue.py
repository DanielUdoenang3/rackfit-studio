"""
Loads a catalogue file into the database, and optionally its garment pictures into Cloudinary.

    python -m app.scripts.import_catalogue catalogue.json
    python -m app.scripts.import_catalogue catalogue.json --garments ./garments --pictures ./pictures

catalogue.json is a list of products in the frontend's catalogue shape
(src/domain/catalog/schema.ts), or {"products": [...]}. Every product is checked before anything
is saved; existing products with the same id are replaced, keeping their uploaded pictures.

--garments: a folder of garment pictures for photo try-on, one per colour, named
            <product id>.<colour id>.png (or .jpg / .jpeg / .webp), e.g. halo-bomber.lilac.png
--pictures: the same, for shop display pictures of colours without a rendered still.
"""
import argparse
import asyncio
import json
import sys
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException, UploadFile
from pydantic import ValidationError

from app.schema.product import ProductImport
from app.services.admin.product import import_products, upload_colour_picture, upload_garment_image
from app.utils.cache import close_cache, init_cache
from app.utils.database import SessionLocal

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def _pictures(folder: Path):
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in EXTENSIONS and path.stem.count(".") == 1:
            product_id, colour_id = path.stem.split(".")
            yield product_id, colour_id, path


async def _upload_folder(folder: Path, upload, db, cache, label: str) -> int:
    failures = 0
    for product_id, colour_id, path in _pictures(folder):
        file = UploadFile(file=BytesIO(path.read_bytes()), filename=path.name)
        try:
            await upload(product_id, colour_id, file, db, cache)
            print(f"  {label}: {product_id}.{colour_id}")
        except HTTPException as error:
            failures += 1
            detail = error.detail.get("message") if isinstance(error.detail, dict) else error.detail
            print(f"  {label} FAILED: {path.name}: {detail}", file=sys.stderr)
    return failures


async def run(catalogue: Path, garments: Path | None, pictures: Path | None) -> int:
    raw = json.loads(catalogue.read_text(encoding="utf-8"))
    try:
        data = ProductImport.model_validate(raw if isinstance(raw, dict) else {"products": raw})
    except ValidationError as error:
        for problem in error.errors():
            where = ".".join(str(p) for p in problem["loc"])
            print(f"{where}: {problem['msg'].removeprefix('Value error, ')}", file=sys.stderr)
        print("Nothing was imported.", file=sys.stderr)
        return 1

    cache = await init_cache()
    failures = 0
    try:
        with SessionLocal() as db:
            result = await import_products(data, db, cache)
            print(f"{result['message']} Created: {len(result['data']['created'])}, "
                  f"updated: {len(result['data']['updated'])}.")
            if garments:
                failures += await _upload_folder(garments, upload_garment_image, db, cache, "garment picture")
            if pictures:
                failures += await _upload_folder(pictures, upload_colour_picture, db, cache, "colour picture")
    finally:
        await close_cache()
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Import a RackFit catalogue file.")
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("--garments", type=Path, help="Folder of <product>.<colour>.png garment pictures")
    parser.add_argument("--pictures", type=Path, help="Folder of <product>.<colour>.png colour pictures")
    args = parser.parse_args()
    for folder in (args.garments, args.pictures):
        if folder and not folder.is_dir():
            parser.error(f"{folder} is not a folder")
    return asyncio.run(run(args.catalogue, args.garments, args.pictures))


if __name__ == "__main__":
    sys.exit(main())
