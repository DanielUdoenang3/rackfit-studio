"""
Shoppers' own tees, and the community lookbook they are published in.

    draft ──publish──> published ──enough reports, or an admin──> hidden
      └──(only if an admin turned approval on)──> pending ──approved──> published

Everyone may look at published designs. Everything else needs an account. Someone else's draft
looks exactly like a design that does not exist.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import UploadFile, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload, undefer
from uuid_extensions import uuid7

from app.models.customer import Customer
from app.models.design import DESIGN_STATUSES, Design, DesignLike, DesignReport
from app.schema.design import ReportDesign, ReviewDesign
from app.services.photo import MAX_GARMENT_BYTES, clean_artwork
from app.services.shop_settings import read_settings
from app.utils import cloudinary as storage
from app.utils.cache import Cache, get_or_set
from app.utils.custom_response import error_response, success_response
from app.utils.dates import utc
from app.utils.rate_limit import limit

log = logging.getLogger(__name__)

FOLDER = "rackfit/designs"
MAX_DESIGNS = 100
MAX_ARTWORK_BYTES = 5 * 1024 * 1024
PICTURES = ("front", "back", "preview")

LOOKBOOK_CACHE_SECONDS = 30
_VERSION_KEY = "lookbook:version"
SORTS = {
    "newest": (Design.published_at.desc(), Design.id.desc()),
    "popular": ((Design.likes_count + Design.try_ons_count).desc(), Design.published_at.desc(), Design.id.desc()),
}


async def _lookbook_changed(cache: Cache) -> None:
    """Cached lookbook pages carry this number, so raising it retires them all at once."""
    await cache.incr(_VERSION_KEY, 7 * 24 * 3600)


# ─── Serialising ────────────────────────────────────────────────────────────────

def _public(design: Design) -> dict:
    return {
        "id": design.id,
        "title": design.title,
        "description": design.description,
        "colour_id": design.colour_id,
        "front_url": design.front_url,
        "back_url": design.back_url,
        "preview_url": design.preview_url,
        "variant_id": f"design.{design.id}",  # Send this to POST /try-ons to wear it on a photo
        "designer": design.customer.public_name,
        "likes": design.likes_count,
        "try_ons": design.try_ons_count,
        "published_at": utc(design.published_at),
    }


def _mine(design: Design, artwork: bool = False) -> dict:
    data = {
        **_public(design), "status": design.status, "hidden_reason": design.hidden_reason,
        "created_at": utc(design.created_at), "updated_at": utc(design.updated_at),
    }
    if artwork:
        data["artwork"] = design.artwork
    return data


# ─── Lookups ────────────────────────────────────────────────────────────────────

def _not_found():
    error_response(status_code=status.HTTP_404_NOT_FOUND, message="Design not found.")


def _own(db: Session, design_id: str, customer: Customer, artwork: bool = False) -> Design:
    query = select(Design).options(joinedload(Design.customer)).where(Design.id == design_id, Design.customer_id == customer.id)
    if artwork:
        query = query.options(undefer(Design.artwork))
    design = db.execute(query).scalar_one_or_none()
    if design is None:
        _not_found()
    return design


def _published(db: Session, design_id: str) -> Design:
    design = db.execute(
        select(Design).options(joinedload(Design.customer)).where(Design.id == design_id, Design.status == "published")
    ).scalar_one_or_none()
    if design is None:
        _not_found()
    return design


# ─── Making a design ────────────────────────────────────────────────────────────

def _bad(message: str):
    error_response(status_code=status.HTTP_400_BAD_REQUEST, message=message)


def _text(value: Optional[str], name: str, longest: int) -> Optional[str]:
    if value is None:
        return None
    value = " ".join(value.split()) if name == "title" else value.strip()
    if len(value) > longest:
        _bad(f"The {name} can be up to {longest} characters.")
    return value


async def _read_artwork(file: Optional[UploadFile]) -> Optional[dict]:
    """The designer's own data. Only ever given back to its owner."""
    if file is None:
        return None
    raw = await file.read(MAX_ARTWORK_BYTES + 1)
    if len(raw) > MAX_ARTWORK_BYTES:
        _bad("This design is too large to save. Use smaller pictures in it.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    # PostgreSQL cannot store the character \u0000
    if not isinstance(data, dict) or b"\\u0000" in raw:
        _bad("The artwork must be a JSON object.")
    return data


async def _upload_pictures(design_id: str, files: dict) -> dict:
    """Cleans every picture before storing any, so a bad one leaves nothing behind."""
    chosen = {side: file for side, file in files.items() if file is not None}
    if not chosen:
        return {}
    if not storage.is_configured():
        error_response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, message="Pictures cannot be saved right now.")
    cleaned = {}
    for side, file in chosen.items():
        raw = await file.read(MAX_GARMENT_BYTES + 1)
        try:
            cleaned[side] = await asyncio.to_thread(clean_artwork, raw)
        except ValueError as error:
            _bad(f"{side.capitalize()}: {error}")
    try:
        stored = await asyncio.gather(*(
            storage.upload_image(data, public_id=f"{design_id}.{side}", folder=FOLDER) for side, data in cleaned.items()
        ))
    except Exception:
        log.warning("a design's pictures could not be stored")
        error_response(status_code=status.HTTP_502_BAD_GATEWAY, message="The pictures could not be saved. Try again.")
    return dict(zip(cleaned, stored))


def _set_pictures(design: Design, pictures: dict) -> None:
    for side, image in pictures.items():
        setattr(design, f"{side}_url", image.url)
        setattr(design, f"{side}_public_id", image.public_id)
        if side == "preview":
            design.preview_version = image.version


def _publish(db: Session, design: Design) -> str:
    """Goes live at once, unless an admin has turned approval on. Returns what to tell the shopper."""
    if design.status == "hidden":
        error_response(
            status_code=status.HTTP_403_FORBIDDEN, message="This design was hidden by our team and cannot be published.",
            data={"code": "DESIGN_HIDDEN"},
        )
    if not design.preview_url or not (design.front_url or design.back_url):
        _bad("Add your artwork and a preview picture before publishing.")
    if read_settings(db).designs_need_approval:
        design.status = "pending"
        return "Sent for approval. It will appear in the lookbook once approved."
    if design.status != "published":
        design.status, design.published_at = "published", design.published_at or datetime.now(timezone.utc)
    return "Published. Your design is in the lookbook."


async def create_design(
    *, title: str, description: Optional[str], colour_id: str, publish: bool, artwork: Optional[UploadFile],
    files: dict, db: Session, cache: Cache, customer: Customer,
):
    await limit(cache, f"design:{customer.id}", 60, 3600)
    title = _text(title, "title", 80)
    if not title:
        _bad("Give your design a title.")
    if publish and not (files["preview"] and (files["front"] or files["back"])):
        _bad("Add your artwork and a preview picture before publishing.")
    owned = db.execute(select(func.count()).select_from(Design).where(Design.customer_id == customer.id)).scalar_one()
    if owned >= MAX_DESIGNS:
        _bad(f"You can keep up to {MAX_DESIGNS} designs. Delete one to make room.")
    design = Design(
        id=str(uuid7()), customer_id=customer.id, title=title, description=_text(description, "description", 500) or None,
        colour_id=_text(colour_id, "colour", 64) or "chalk", status="draft", artwork=await _read_artwork(artwork),
        likes_count=0, try_ons_count=0,
    )
    db.commit()  # Not in a transaction while the pictures upload
    _set_pictures(design, await _upload_pictures(design.id, files))
    message = _publish(db, design) if publish else "Design saved."
    db.add(design)
    db.commit()
    await _lookbook_changed(cache)
    return success_response(
        status_code=status.HTTP_201_CREATED, message=message, data=_mine(_own(db, design.id, customer, True), artwork=True)
    )


async def update_design(
    design_id: str, *, title: Optional[str], description: Optional[str], colour_id: Optional[str],
    artwork: Optional[UploadFile], files: dict, db: Session, cache: Cache, customer: Customer,
):
    await limit(cache, f"design:{customer.id}", 60, 3600)
    _own(db, design_id, customer)
    title = _text(title, "title", 80)
    if title == "":
        _bad("Give your design a title.")
    description, colour_id = _text(description, "description", 500), _text(colour_id, "colour", 64)
    new_artwork = await _read_artwork(artwork)
    db.commit()
    pictures = await _upload_pictures(design_id, files)

    design = _own(db, design_id, customer, artwork=True)
    if title is not None:
        design.title = title
    if description is not None:
        design.description = description or None
    if colour_id:
        design.colour_id = colour_id
    if new_artwork is not None:
        design.artwork = new_artwork
    _set_pictures(design, pictures)
    # With approval on, an approved design cannot quietly be turned into something else.
    if design.status == "published" and read_settings(db).designs_need_approval:
        design.status = "pending"
    db.commit()
    db.refresh(design)
    await _lookbook_changed(cache)
    return success_response(status_code=status.HTTP_200_OK, message="Design saved.", data=_mine(design, artwork=True))


async def publish_design(design_id: str, db: Session, cache: Cache, customer: Customer):
    design = _own(db, design_id, customer)
    message = _publish(db, design)
    db.commit()
    await _lookbook_changed(cache)
    return success_response(status_code=status.HTTP_200_OK, message=message, data=_mine(design))


async def unpublish_design(design_id: str, db: Session, cache: Cache, customer: Customer):
    design = _own(db, design_id, customer)
    if design.status in ("published", "pending"):
        design.status = "draft"
        db.commit()
        await _lookbook_changed(cache)
    return success_response(status_code=status.HTTP_200_OK, message="Taken out of the lookbook.", data=_mine(design))


async def delete_design(design_id: str, db: Session, cache: Cache, customer: Customer):
    design = _own(db, design_id, customer)
    pictures = [getattr(design, f"{side}_public_id") for side in PICTURES]
    db.delete(design)
    db.commit()
    await asyncio.gather(*(storage.delete_image(p) for p in pictures if p))
    await _lookbook_changed(cache)
    return success_response(status_code=status.HTTP_200_OK, message="Design deleted.")


async def list_my_designs(db: Session, customer: Customer):
    designs = db.execute(
        select(Design).options(joinedload(Design.customer)).where(Design.customer_id == customer.id)
        .order_by(Design.updated_at.desc(), Design.id.desc())
    ).scalars().all()
    return success_response(
        status_code=status.HTTP_200_OK, message="Designs retrieved successfully.",
        data={"designs": [_mine(d) for d in designs], "total": len(designs)},
    )


async def get_my_design(design_id: str, db: Session, customer: Customer):
    return success_response(
        status_code=status.HTTP_200_OK, message="Design retrieved successfully.", data=_mine(_own(db, design_id, customer, True), True)
    )


# ─── The lookbook ───────────────────────────────────────────────────────────────

def _liked(db: Session, customer: Optional[Customer], ids: List[str]) -> set:
    if customer is None or not ids:
        return set()
    return set(db.execute(
        select(DesignLike.design_id).where(DesignLike.customer_id == customer.id, DesignLike.design_id.in_(ids))
    ).scalars().all())


async def list_lookbook(db: Session, cache: Cache, customer: Optional[Customer], sort: str, page: int, page_size: int):
    async def load():
        where = Design.status == "published"
        total = db.execute(select(func.count()).select_from(Design).where(where)).scalar_one()
        designs = db.execute(
            select(Design).options(joinedload(Design.customer)).where(where).order_by(*SORTS[sort])
            .offset((page - 1) * page_size).limit(page_size)
        ).scalars().all()
        return {"designs": [_public(d) for d in designs],
                "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size}}

    version = await cache.read_counter(_VERSION_KEY)
    data = await get_or_set(cache, f"lookbook:v1:{version}:{sort}:{page}:{page_size}", LOOKBOOK_CACHE_SECONDS, load)
    # Never cached: it is about the person asking
    liked = _liked(db, customer, [d["id"] for d in data["designs"]])
    for design in data["designs"]:
        design["liked"] = design["id"] in liked
    return success_response(status_code=status.HTTP_200_OK, message="Lookbook retrieved successfully.", data=data)


async def get_lookbook_design(design_id: str, db: Session, customer: Optional[Customer]):
    design = _published(db, design_id)
    return success_response(
        status_code=status.HTTP_200_OK, message="Design retrieved successfully.",
        data={**_public(design), "liked": bool(_liked(db, customer, [design.id]))},
    )


async def set_like(design_id: str, liked: bool, db: Session, customer: Customer):
    """The like and its count change together, and only when something really changed."""
    _published(db, design_id)
    if liked:
        changed = db.execute(
            insert(DesignLike).values(design_id=design_id, customer_id=customer.id)
            .on_conflict_do_nothing(constraint="uq_design_likes_person").returning(DesignLike.id)
        ).first()
    else:
        changed = db.execute(
            delete(DesignLike).where(DesignLike.design_id == design_id, DesignLike.customer_id == customer.id).returning(DesignLike.id)
        ).first()
    if changed:
        db.execute(
            update(Design).where(Design.id == design_id)
            .values(likes_count=Design.likes_count + (1 if liked else -1), updated_at=Design.updated_at)
        )
    db.commit()
    likes = db.execute(select(Design.likes_count).where(Design.id == design_id)).scalar_one_or_none() or 0
    return success_response(
        status_code=status.HTTP_200_OK, message="Liked." if liked else "Like removed.", data={"liked": liked, "likes": likes}
    )


async def report_design(design_id: str, data: ReportDesign, db: Session, cache: Cache, customer: Customer):
    """One report for each person. Enough of them hide the design until an admin has looked."""
    design = _published(db, design_id)
    if design.customer_id == customer.id:
        _bad("This is your own design. You can take it down yourself.")
    db.execute(
        insert(DesignReport).values(design_id=design_id, customer_id=customer.id, reason=data.reason, note=data.note)
        .on_conflict_do_nothing(constraint="uq_design_reports_person")
    )
    open_reports = db.execute(
        select(func.count()).select_from(DesignReport).where(DesignReport.design_id == design_id, DesignReport.resolved_at.is_(None))
    ).scalar_one()
    hidden = open_reports >= read_settings(db).design_report_limit
    if hidden:
        design.status, design.hidden_reason = "hidden", "Reported by other shoppers. Our team is checking it."
    db.commit()
    if hidden:
        log.info("design %s hidden after %d reports", design_id, open_reports)
        await _lookbook_changed(cache)
    return success_response(status_code=status.HTTP_200_OK, message="Thank you. Our team will look at this design.")


# ─── Photo try-on ───────────────────────────────────────────────────────────────

def find_wearable(db: Session, design_id: str, customer_id: str) -> Optional[Design]:
    """A published design, or the shopper's own, with a preview to dress them in."""
    return db.execute(
        select(Design).where(
            Design.id == design_id, Design.preview_url.is_not(None),
            or_(Design.status == "published", Design.customer_id == customer_id),
        )
    ).scalar_one_or_none()


def count_try_on(db: Session, design_id: str) -> None:
    db.execute(
        update(Design).where(Design.id == design_id)
        .values(try_ons_count=Design.try_ons_count + 1, updated_at=Design.updated_at)
    )
    db.commit()


# ─── Admin ──────────────────────────────────────────────────────────────────────

def _admin(design: Design, reports: list) -> dict:
    return {
        **_mine(design),
        "designer": {"id": design.customer.id, "name": design.customer.name, "email": design.customer.email},
        "reports": [{"reason": r.reason, "note": r.note, "resolved": r.resolved_at is not None, "created_at": utc(r.created_at)} for r in reports],
        "open_reports": sum(1 for r in reports if r.resolved_at is None),
    }


def _reports(db: Session, ids: List[str]) -> dict:
    found: dict = {i: [] for i in ids}
    for report in db.execute(
        select(DesignReport).where(DesignReport.design_id.in_(ids)).order_by(DesignReport.created_at.desc())
    ).scalars().all():
        found[report.design_id].append(report)
    return found


async def admin_list_designs(db: Session, page: int, page_size: int, status_filter: Optional[str], reported: Optional[bool]):
    where = []
    if status_filter:
        if status_filter not in DESIGN_STATUSES:
            return error_response(status_code=status.HTTP_400_BAD_REQUEST, message=f"status must be one of: {', '.join(DESIGN_STATUSES)}.")
        where.append(Design.status == status_filter)
    else:
        where.append(Design.status != "draft")  # Drafts are private until published
    if reported:
        where.append(Design.id.in_(select(DesignReport.design_id).where(DesignReport.resolved_at.is_(None))))
    if status_filter == "draft":
        return error_response(status_code=status.HTTP_403_FORBIDDEN, message="Drafts are private to their designers.")
    total = db.execute(select(func.count()).select_from(Design).where(*where)).scalar_one()
    designs = db.execute(
        select(Design).options(joinedload(Design.customer)).where(*where).order_by(Design.updated_at.desc(), Design.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()
    reports = _reports(db, [d.id for d in designs])
    return success_response(
        status_code=status.HTTP_200_OK, message="Designs retrieved successfully.",
        data={"designs": [_admin(d, reports[d.id]) for d in designs],
              "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size}},
    )


async def review_design(design_id: str, data: ReviewDesign, db: Session, cache: Cache):
    design = db.execute(
        select(Design).options(joinedload(Design.customer)).where(Design.id == design_id, Design.status != "draft")
    ).scalar_one_or_none()
    if design is None:
        _not_found()
    now = datetime.now(timezone.utc)
    if data.action == "publish":
        design.status, design.hidden_reason, design.published_at = "published", None, design.published_at or now
    else:
        design.status, design.hidden_reason = "hidden", data.reason or "It does not follow our guidelines."
    # Decided either way: these reports no longer count towards hiding it again.
    db.execute(update(DesignReport).where(DesignReport.design_id == design_id, DesignReport.resolved_at.is_(None)).values(resolved_at=now))
    db.commit()
    db.refresh(design)
    await _lookbook_changed(cache)
    return success_response(
        status_code=status.HTTP_200_OK, message="Design published." if data.action == "publish" else "Design hidden.",
        data=_admin(design, _reports(db, [design_id])[design_id]),
    )
