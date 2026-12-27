from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import Field, model_validator

from app.schema.customer import Address, Input, PieceInput

MAX_PER_LINE = 20


class CartAdd(PieceInput):
    quantity: int = Field(1, ge=1, le=MAX_PER_LINE)


class CartQuantity(Input):
    quantity: int = Field(..., ge=1, le=MAX_PER_LINE)


class CreateOrder(Input):
    address: Address
    note: Optional[str] = Field(None, max_length=500, description="For the shop, e.g. delivery instructions")
    save_address: bool = Field(True, description="Remember this address for next time")
    # Safety nets, both optional but recommended
    idempotency_key: Optional[str] = Field(
        None, pattern=r"^[A-Za-z0-9_-]{16,64}$", description="Repeating a request with the same key returns the same order"
    )
    expected_total: Optional[Decimal] = Field(
        None, ge=0, description="The total the shopper saw. Refused with PRICE_CHANGED if it is no longer right"
    )


class VerifyPayment(Input):
    reference: str = Field(..., min_length=6, max_length=64, pattern=r"^[A-Za-z0-9.=_-]+$")


# ─── Admin ──────────────────────────────────────────────────────────────────────

class StockLine(Input):
    colour_id: str = Field(..., max_length=64)
    size_id: str = Field(..., max_length=64)
    quantity: int = Field(..., ge=0, le=100_000)


class SetStock(Input):
    items: List[StockLine] = Field(..., min_length=1, max_length=500)


class AdjustStock(Input):
    colour_id: str = Field(..., max_length=64)
    size_id: str = Field(..., max_length=64)
    change: int = Field(..., ge=-100_000, le=100_000, description="Added to what is there: 10 or -2")


class UpdateOrder(Input):
    status: Optional[Literal["shipped", "delivered", "cancelled"]] = None
    admin_note: Optional[str] = Field(None, max_length=500, description="Private. Customers never see it")
    restock: Optional[bool] = Field(
        None, description="When cancelling: put the pieces back in stock? Default: yes, unless already shipped"
    )
    attention_resolved: bool = Field(False, description="Clears the order's attention message")


class RecordRefund(Input):
    note: str = Field(..., min_length=3, max_length=500, description="Why, and how it was refunded")
    amount: Optional[Decimal] = Field(None, gt=0, max_digits=12, decimal_places=2, description="Default: the full total")


class UpdateShopSettings(Input):
    delivery_fee: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2, description="Flat fee in naira")
    designs_need_approval: Optional[bool] = None
    design_report_limit: Optional[int] = Field(None, ge=1, le=100)

    @model_validator(mode="after")
    def _something(self):
        if not self.model_fields_set or any(getattr(self, f) is None for f in self.model_fields_set):
            raise ValueError("Send at least one setting, and no empty values.")
        return self
