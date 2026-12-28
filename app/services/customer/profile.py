"""The customer's own details, saved measurements and saved pieces."""
from datetime import datetime, timezone
from typing import List

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.models.customer import BodyProfile, Customer, SavedItem
from app.models.product import Product, ProductColourway
from app.schema.customer import BodyProfileInput, PieceInput, UpdateCustomer
from app.utils.custom_response import error_response, success_response
from app.utils.dates import utc

MAX_SAVED = 200


def serialize_customer(customer: Customer) -> dict:
    return {
        "id": customer.id,
        "name": customer.name,
        "display_name": customer.public_name,
        "email": customer.email,
        "phone": customer.phone,
        "email_verified": customer.email_verified,
        "default_address": customer.default_address,
        "created_at": utc(customer.created_at),
    }


async def get_profile(customer: Customer):
    return success_response(
        status_code=status.HTTP_200_OK, message="Profile retrieved successfully.", data=serialize_customer(customer)
    )


async def update_profile(data: UpdateCustomer, db: Session, customer: Customer):
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(customer, field, value)
    db.commit()
    db.refresh(customer)
    return success_response(
        status_code=status.HTTP_200_OK, message="Profile updated successfully.", data=serialize_customer(customer)
    )


# ─── Saved measurements ─────────────────────────────────────────────────────────

# Newer than the website's first version, which does not send them and must not wipe them.
OPTIONAL_POINTS = ("height", "inseam", "foot_length", "foot_width")


def _serialize_body(body: BodyProfile) -> dict:
    return {
        "preset": body.preset,
        "volume": float(body.volume) if body.volume is not None else None,
        "chest": float(body.chest), "waist": float(body.waist),
        "hip": float(body.hip), "shoulder": float(body.shoulder),
        **{point: float(getattr(body, point)) if getattr(body, point) is not None else None for point in OPTIONAL_POINTS},
        "measured": list(body.measured or []),
        "unit": body.unit,
        "skin_tone": body.skin_tone,
        "updated_at": utc(body.updated_at),
    }


async def get_measurements(db: Session, customer: Customer):
    body = db.execute(select(BodyProfile).where(BodyProfile.customer_id == customer.id)).scalar_one_or_none()
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Measurements retrieved successfully." if body else "No measurements saved yet.",
        data={"measurements": _serialize_body(body) if body else None},
    )


async def save_measurements(data: BodyProfileInput, db: Session, customer: Customer):
    """Replaces the whole set, except the newer points that the page did not send: those stay as they are."""
    values = data.model_dump()
    # One save at a time for each customer, so two of them cannot mix.
    db.execute(select(Customer.id).where(Customer.id == customer.id).with_for_update())
    old = db.execute(
        select(BodyProfile).where(BodyProfile.customer_id == customer.id).execution_options(populate_existing=True)
    ).scalar_one_or_none()
    for point in OPTIONAL_POINTS:
        if point not in data.model_fields_set:
            values[point] = getattr(old, point) if old else None
            if old and point in (old.measured or []) and point not in values["measured"]:
                values["measured"].append(point)
    values["measured"] = [point for point in values["measured"] if values[point] is not None]
    body = db.execute(
        insert(BodyProfile).values(customer_id=customer.id, **values)
        .on_conflict_do_update(index_elements=[BodyProfile.customer_id], set_={**values, "updated_at": datetime.now(timezone.utc)})
        .returning(BodyProfile), execution_options={"populate_existing": True},
    ).scalar_one()
    db.commit()
    return success_response(
        status_code=status.HTTP_200_OK, message="Measurements saved.", data={"measurements": _serialize_body(body)}
    )


async def delete_measurements(db: Session, customer: Customer):
    db.execute(delete(BodyProfile).where(BodyProfile.customer_id == customer.id))
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Measurements deleted.")


# ─── Saved pieces ───────────────────────────────────────────────────────────────

def find_piece(db: Session, piece: PieceInput) -> ProductColourway | None:
    """The colour of an active product, if it exists and has this size."""
    colourway = db.execute(
        select(ProductColourway).join(Product).options(joinedload(ProductColourway.product))
        .where(Product.slug == piece.product_id, ProductColourway.slug == piece.colour_id, Product.is_active.is_(True))
    ).scalar_one_or_none()
    if colourway is None or not any(s["id"] == piece.size_id for s in colourway.product.sizes or []):
        return None
    return colourway


def piece_not_found():
    error_response(
        status_code=status.HTTP_404_NOT_FOUND, message="That piece is no longer in the shop.", data={"code": "PIECE_NOT_FOUND"}
    )


def _saved(db: Session, customer: Customer) -> dict:
    rows = db.execute(
        select(SavedItem).join(SavedItem.colourway).join(ProductColourway.product)
        .options(joinedload(SavedItem.colourway).joinedload(ProductColourway.product))
        .where(SavedItem.customer_id == customer.id, Product.is_active.is_(True))
        .order_by(SavedItem.saved_at.desc(), SavedItem.id.desc())
    ).scalars().all()
    items = [{
        "product_id": r.colourway.product.slug, "colour_id": r.colourway.slug,
        "size_id": r.size_id, "saved_at": utc(r.saved_at),
    } for r in rows]
    return {"items": items, "total": len(items)}


def _save(db: Session, customer: Customer, colourway: ProductColourway, size_id: str, replace: bool = True) -> None:
    now = datetime.now(timezone.utc)
    statement = insert(SavedItem).values(customer_id=customer.id, colourway_id=colourway.id, size_id=size_id, saved_at=now)
    if replace:
        statement = statement.on_conflict_do_update(constraint="uq_saved_items_piece", set_={"size_id": size_id, "saved_at": now})
    else:
        statement = statement.on_conflict_do_nothing(constraint="uq_saved_items_piece")
    db.execute(statement)


def _room_left(db: Session, customer: Customer) -> int:
    return MAX_SAVED - len(db.execute(select(SavedItem.id).where(SavedItem.customer_id == customer.id)).all())


async def list_saved(db: Session, customer: Customer):
    return success_response(status_code=status.HTTP_200_OK, message="Saved pieces retrieved successfully.", data=_saved(db, customer))


async def save_piece(data: PieceInput, db: Session, customer: Customer):
    colourway = find_piece(db, data)
    if colourway is None:
        piece_not_found()
    if _room_left(db, customer) <= 0:
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message=f"You can save up to {MAX_SAVED} pieces.")
    _save(db, customer, colourway, data.size_id)
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Piece saved.", data=_saved(db, customer))


async def sync_saved(items: List[PieceInput], db: Session, customer: Customer):
    """Adds what was saved in this browser before signing in. Never replaces what the account has."""
    room = _room_left(db, customer)
    for piece in items[:max(0, room)]:
        colourway = find_piece(db, piece)
        if colourway is not None:  # Pieces that left the shop are skipped
            _save(db, customer, colourway, piece.size_id, replace=False)
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Saved pieces combined.", data=_saved(db, customer))


async def remove_saved(product_id: str, colour_id: str, db: Session, customer: Customer):
    ids = select(ProductColourway.id).join(Product).where(Product.slug == product_id, ProductColourway.slug == colour_id)
    db.execute(delete(SavedItem).where(SavedItem.customer_id == customer.id, SavedItem.colourway_id.in_(ids)))
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Piece removed.", data=_saved(db, customer))


async def clear_saved(db: Session, customer: Customer):
    db.execute(delete(SavedItem).where(SavedItem.customer_id == customer.id))
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Saved pieces cleared.", data=_saved(db, customer))
