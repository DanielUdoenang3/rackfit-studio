"""
What the API answers, so that /openapi.json describes it and a renamed field fails a test.

Only documentation and a check: every field must be there, and anything extra passes through
unchanged (extra="allow"). Routes use response_model_exclude_unset, so an optional field that was
left out stays out and never turns into null.
"""
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict


class Out(BaseModel):
    model_config = ConfigDict(extra="allow")


class Reply(Out):
    """The envelope around every reply."""
    status: Literal["success"]
    status_code: int
    message: str
    data: dict


class Pagination(Out):
    page: int
    page_size: int
    total: int
    total_pages: int


# ─── Brands ─────────────────────────────────────────────────────────────────────

class RangeOut(Out):
    min: float
    max: float


class ChartSizeOut(Out):
    label: str
    body: Dict[str, RangeOut] = {}
    footLengthMm: float = 0
    footWidthMm: float = 0


class ChartOut(Out):
    category: str
    cut: str
    sizes: List[ChartSizeOut]


class BrandOut(Out):
    id: str
    name: str
    charts: List[ChartOut]


class BrandData(Out):
    brand: BrandOut


class BrandReply(Reply):
    data: BrandData


class AdminBrandOut(BrandOut):
    products: int


class AdminBrandsData(Out):
    brands: List[AdminBrandOut]
    total: int


class AdminBrandsReply(Reply):
    data: AdminBrandsData


# ─── Products. A field with a default may be left out ───────────────────────────

class PriceOut(Out):
    amount: float
    currency: str
    placeholder: bool


class ColourOut(Out):
    id: str
    label: str
    hex: str
    trimHex: str
    available: bool
    photo: bool
    picture: str = ""


class SizeOut(Out):
    id: str
    label: str
    system: str
    garment: Dict[str, float]
    provenance: str
    available: bool
    footLengthMm: float = 0
    footWidthMm: float = 0


class EaseOut(RangeOut):
    critical: bool


class StretchPercentOut(Out):
    across: float
    along: float = 0


class BrandNameOut(Out):
    id: str
    name: str


class AssetOut(Out):
    kind: str
    finish: str
    version: int
    coversFootCm: float
    fittedSizeIds: List[str]


class ProductOut(Out):
    id: str
    name: str
    category: str
    summary: str
    material: str
    stretch: Optional[str]
    tolerance: Dict[str, float] = {}
    stretchPercent: StretchPercentOut = None
    toeShape: str = ""
    brand: BrandNameOut = None
    price: PriceOut
    hero: bool
    fresh: bool
    modes: List[str]
    colorways: List[ColourOut]
    sizes: List[SizeOut]
    defaultSizeId: str
    compareSizeIds: List[str] = []
    easeBands: Dict[str, EaseOut]
    asset: AssetOut
    rights: Dict[str, str]
    stock: Dict[str, Dict[str, int]]


class ProductsData(Out):
    products: List[ProductOut]
    total: int


class ProductsReply(Reply):
    data: ProductsData


class ProductReply(Reply):
    data: ProductOut


class AdminProductOut(ProductOut):
    uuid: str
    isActive: bool
    sortOrder: int
    createdAt: str
    updatedAt: str


class AdminProductReply(Reply):
    data: AdminProductOut


class AdminProductsData(Out):
    products: List[AdminProductOut]
    pagination: Pagination


class AdminProductsReply(Reply):
    data: AdminProductsData


# ─── The shopper ────────────────────────────────────────────────────────────────

class BodyOut(Out):
    preset: str
    volume: Optional[float]
    chest: float
    waist: float
    hip: float
    shoulder: float
    height: Optional[float]
    inseam: Optional[float]
    foot_length: Optional[float]
    foot_width: Optional[float]
    measured: List[str]
    unit: str
    skin_tone: str
    updated_at: str


class MeasurementsData(Out):
    measurements: Optional[BodyOut]


class MeasurementsReply(Reply):
    data: MeasurementsData


class ProblemOut(Out):
    code: str
    message: str


class PieceOut(Out):
    product_id: str
    product_name: str
    colour_id: str
    colour_label: str
    size_id: str
    size_label: str
    picture_url: Optional[str]
    unit_price: float
    quantity: int
    line_total: float


class CartLineOut(PieceOut):
    id: str
    in_stock: int
    problem: Optional[ProblemOut]


class CartData(Out):
    items: List[CartLineOut]
    count: int
    currency: str
    subtotal: float
    delivery_fee: Optional[float]
    total: Optional[float]
    can_check_out: bool


class CartReply(Reply):
    data: CartData


class OrderOut(Out):
    id: str
    order_number: str
    status: str
    is_paid: bool
    items: List[PieceOut]
    currency: str
    subtotal: float
    delivery_fee: float
    total: float
    delivery_address: Dict[str, str]
    customer_note: Optional[str]
    pay_before: Optional[str]
    cancel_reason: Optional[str]
    refunded: bool
    refund_amount: Optional[float]
    created_at: str
    paid_at: Optional[str]
    shipped_at: Optional[str]
    delivered_at: Optional[str]
    cancelled_at: Optional[str]
    refunded_at: Optional[str]


# ─── The dashboard ──────────────────────────────────────────────────────────────

class LowStockOut(Out):
    product_id: str
    product_name: str
    colour_id: str
    colour_label: str
    size_id: str
    size_label: str
    quantity: int


class LowStockData(Out):
    items: List[LowStockOut]
    total: int


class LowStockReply(Reply):
    data: LowStockData


class CustomerOut(Out):
    id: str
    name: str
    email: str
    phone: Optional[str]
    paid_orders: int
    total_spent: float
    created_at: str


class CustomersData(Out):
    customers: List[CustomerOut]
    pagination: Pagination


class CustomersReply(Reply):
    data: CustomersData


class PersonOut(Out):
    id: str
    name: str
    email: str


class BuyerOut(PersonOut):
    phone: Optional[str]


class PaymentOut(Out):
    reference: str
    status: str
    amount: float
    currency: str
    channel: Optional[str]
    created_at: str
    paid_at: Optional[str]


class AdminOrderOut(OrderOut):
    customer: BuyerOut
    payments: List[PaymentOut]
    admin_note: Optional[str]
    refund_note: Optional[str]
    attention: Optional[str]
    next_statuses: List[str]


class AdminOrderReply(Reply):
    data: AdminOrderOut


class AdminOrdersData(Out):
    orders: List[AdminOrderOut]
    pagination: Pagination
    counts: Dict[str, int]


class AdminOrdersReply(Reply):
    data: AdminOrdersData


class ReportOut(Out):
    reason: str
    note: Optional[str]
    resolved: bool
    created_at: str


class AdminDesignOut(Out):
    id: str
    title: str
    description: Optional[str]
    colour_id: str
    front_url: Optional[str]
    back_url: Optional[str]
    preview_url: Optional[str]
    status: str
    hidden_reason: Optional[str]
    designer: PersonOut
    reports: List[ReportOut]
    open_reports: int


class AdminDesignReply(Reply):
    data: AdminDesignOut


class AdminDesignsData(Out):
    designs: List[AdminDesignOut]
    pagination: Pagination


class AdminDesignsReply(Reply):
    data: AdminDesignsData
