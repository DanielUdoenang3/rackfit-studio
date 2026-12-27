from fastapi import Depends
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.schema.customer import BodyProfileInput, PieceInput, SavedSync, UpdateCustomer
from app.services import get_current_customer
from app.services.customer import profile
from app.utils.database import get_db


async def get_profile_controller(customer: Customer = Depends(get_current_customer)):
    return await profile.get_profile(customer)


async def update_profile_controller(
    data: UpdateCustomer, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await profile.update_profile(data=data, db=db, customer=customer)


async def get_measurements_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await profile.get_measurements(db=db, customer=customer)


async def save_measurements_controller(
    data: BodyProfileInput, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await profile.save_measurements(data=data, db=db, customer=customer)


async def delete_measurements_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await profile.delete_measurements(db=db, customer=customer)


async def list_saved_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await profile.list_saved(db=db, customer=customer)


async def save_piece_controller(
    data: PieceInput, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await profile.save_piece(data=data, db=db, customer=customer)


async def sync_saved_controller(
    data: SavedSync, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await profile.sync_saved(items=data.items, db=db, customer=customer)


async def remove_saved_controller(
    product_id: str, colour_id: str, customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)
):
    return await profile.remove_saved(product_id=product_id, colour_id=colour_id, db=db, customer=customer)


async def clear_saved_controller(customer: Customer = Depends(get_current_customer), db: Session = Depends(get_db)):
    return await profile.clear_saved(db=db, customer=customer)
