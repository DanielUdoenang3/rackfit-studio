from fastapi import Depends
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.services import get_try_on_customer, require_same_origin
from app.services.try_on import clear_results
from app.utils.database import get_db


async def clear_session_media_controller(
    _: None = Depends(require_same_origin),
    customer: Customer = Depends(get_try_on_customer),
    db: Session = Depends(get_db),
):
    """Forget every photo try-on of this customer."""
    return await clear_results(db=db, customer_id=customer.id)
