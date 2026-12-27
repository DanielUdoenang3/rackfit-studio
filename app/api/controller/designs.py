from typing import Literal, Optional

from fastapi import Depends, File, Form, Query, UploadFile
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.schema.design import ReportDesign
from app.services import designs, get_current_customer, get_optional_customer
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db

ARTWORK = File(None, description="The designer's own data, as a JSON file, so it can be edited again (up to 5 MB)")
FRONT = File(None, description="The front artwork: PNG with transparency")
BACK = File(None, description="The back artwork: PNG with transparency")
PREVIEW = File(None, description="A picture of the finished tee, front view. Needed to publish")


async def create_design_controller(
    title: str = Form(...), description: Optional[str] = Form(None),
    colour_id: str = Form("chalk", description="The tee's colour"),
    publish: bool = Form(False, description="true puts it in the lookbook straight away"),
    artwork: Optional[UploadFile] = ARTWORK, front: Optional[UploadFile] = FRONT,
    back: Optional[UploadFile] = BACK, preview: Optional[UploadFile] = PREVIEW,
    customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await designs.create_design(
        title=title, description=description, colour_id=colour_id, publish=publish, artwork=artwork,
        files={"front": front, "back": back, "preview": preview}, db=db, cache=cache, customer=customer,
    )


async def update_design_controller(
    design_id: str, title: Optional[str] = Form(None), description: Optional[str] = Form(None), colour_id: Optional[str] = Form(None),
    artwork: Optional[UploadFile] = ARTWORK, front: Optional[UploadFile] = FRONT,
    back: Optional[UploadFile] = BACK, preview: Optional[UploadFile] = PREVIEW,
    customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await designs.update_design(
        design_id, title=title, description=description, colour_id=colour_id, artwork=artwork,
        files={"front": front, "back": back, "preview": preview}, db=db, cache=cache, customer=customer,
    )


async def list_my_designs_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await designs.list_my_designs(db=db, customer=customer)


async def get_my_design_controller(design_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await designs.get_my_design(design_id, db=db, customer=customer)


async def publish_design_controller(
    design_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db), cache: Cache = Depends(get_cache)
):
    return await designs.publish_design(design_id, db=db, cache=cache, customer=customer)


async def unpublish_design_controller(
    design_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db), cache: Cache = Depends(get_cache)
):
    return await designs.unpublish_design(design_id, db=db, cache=cache, customer=customer)


async def delete_design_controller(
    design_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db), cache: Cache = Depends(get_cache)
):
    return await designs.delete_design(design_id, db=db, cache=cache, customer=customer)


async def list_lookbook_controller(
    sort: Literal["newest", "popular"] = Query("newest"), page: int = Query(1, ge=1), page_size: int = Query(24, ge=1, le=60),
    customer: Optional[Customer] = Depends(get_optional_customer), db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await designs.list_lookbook(db=db, cache=cache, customer=customer, sort=sort, page=page, page_size=page_size)


async def get_lookbook_design_controller(
    design_id: str, customer: Optional[Customer] = Depends(get_optional_customer), db: Session = Depends(get_db)
):
    return await designs.get_lookbook_design(design_id, db=db, customer=customer)


async def like_design_controller(design_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await designs.set_like(design_id, True, db=db, customer=customer)


async def unlike_design_controller(design_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await designs.set_like(design_id, False, db=db, customer=customer)


async def report_design_controller(
    design_id: str, data: ReportDesign, customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await designs.report_design(design_id, data=data, db=db, cache=cache, customer=customer)
