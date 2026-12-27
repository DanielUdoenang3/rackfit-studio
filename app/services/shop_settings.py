"""The settings an admin controls: the flat delivery fee and how published designs are handled."""
from fastapi import status
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.commerce import ShopSettings
from app.schema.commerce import UpdateShopSettings
from app.services import paystack
from app.utils import cloudinary as storage
from app.utils.custom_response import success_response
from app.utils.dates import utc
from app.utils.settings import settings


def read_settings(db: Session) -> ShopSettings:
    row = db.get(ShopSettings, 1, populate_existing=True)
    # Before an admin has saved anything
    return row or ShopSettings(id=1, delivery_fee=None, designs_need_approval=False, design_report_limit=3)


def _serialize(row: ShopSettings) -> dict:
    return {
        "delivery_fee": float(row.delivery_fee) if row.delivery_fee is not None else None,
        "currency": "NGN",
        "designs_need_approval": row.designs_need_approval,
        "design_report_limit": row.design_report_limit,
        "updated_at": utc(row.updated_at),
        # What is connected on this server. True or false only, never a key.
        "connected": {
            "paystack": paystack.is_configured(),
            "paystack_live": settings.PAYSTACK_SECRET_KEY.startswith("sk_live_"),
            "email": bool(settings.RESEND_API_KEY and settings.RESEND_EMAIL),
            "pictures": storage.is_configured(),
            "photo_try_on": settings.photo_mode,
        },
    }


async def get_shop_settings(db: Session):
    return success_response(
        status_code=status.HTTP_200_OK, message="Settings retrieved successfully.", data=_serialize(read_settings(db))
    )


async def update_shop_settings(data: UpdateShopSettings, db: Session):
    db.execute(insert(ShopSettings).values(id=1).on_conflict_do_nothing(index_elements=[ShopSettings.id]))
    row = db.get(ShopSettings, 1)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return success_response(status_code=status.HTTP_200_OK, message="Settings updated successfully.", data=_serialize(row))
