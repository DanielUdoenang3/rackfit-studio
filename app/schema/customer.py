import re
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.utils.pass_hash import MAX_PASSWORD_BYTES

STATES = (
    "Abia", "Adamawa", "Akwa Ibom", "Anambra", "Bauchi", "Bayelsa", "Benue", "Borno", "Cross River", "Delta",
    "Ebonyi", "Edo", "Ekiti", "Enugu", "FCT", "Gombe", "Imo", "Jigawa", "Kaduna", "Kano", "Katsina", "Kebbi",
    "Kogi", "Kwara", "Lagos", "Nasarawa", "Niger", "Ogun", "Ondo", "Osun", "Oyo", "Plateau", "Rivers", "Sokoto",
    "Taraba", "Yobe", "Zamfara",
)
_STATES = {s.lower(): s for s in STATES} | {"abuja": "FCT", "federal capital territory": "FCT"}
PHONE = re.compile(r"^(?:\+?234|0)([789][01]\d{8})$")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def password_rules(value: str) -> str:
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes.")
    return value


def nigerian_phone(value: Optional[str]) -> Optional[str]:
    """Accepts 0803..., 234803... or +234803... and stores +234803..."""
    if value is None:
        return None
    match = PHONE.fullmatch(re.sub(r"[\s()-]", "", value))
    if not match:
        raise ValueError("Enter a Nigerian mobile number, e.g. 0803 123 4567.")
    return f"+234{match.group(1)}"


class Passwords(BaseModel):
    """Passwords are taken exactly as typed: spaces at the ends count."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class _Email(BaseModel):
    email: EmailStr = Field(..., max_length=254)

    @field_validator("email")
    @classmethod
    def _lower(cls, v):
        return v.strip().lower()


class RegisterCustomer(_Email, Passwords):
    name: str = Field(..., max_length=120)
    password: str

    _password = field_validator("password")(classmethod(lambda cls, v: password_rules(v)))

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = " ".join(v.split())
        if not v:
            raise ValueError("Enter your name.")
        return v


class LoginCustomer(_Email, Passwords):
    password: str


class EmailOnly(_Email, Input):
    pass


class VerifyCode(_Email, Input):
    otp: str = Field(..., pattern=r"^[0-9]{6}$", description="The six digits from the email")


class RefreshCustomerToken(Input):
    refresh_token: Optional[str] = Field(None, description="Leave out in a browser: the cookie is used")


class ResetPassword(Passwords):
    reset_token: str
    new_password: str

    _password = field_validator("new_password")(classmethod(lambda cls, v: password_rules(v)))


class ChangeCustomerPassword(Passwords):
    current_password: str
    new_password: str

    _password = field_validator("new_password")(classmethod(lambda cls, v: password_rules(v)))


class Address(Input):
    name: str = Field(..., min_length=2, max_length=120, description="Who receives the parcel")
    phone: str
    street: str = Field(..., min_length=4, max_length=200)
    city: str = Field(..., min_length=2, max_length=80)
    state: str = Field(..., description="A Nigerian state, or FCT")

    _phone = field_validator("phone")(classmethod(lambda cls, v: nigerian_phone(v)))

    @field_validator("state")
    @classmethod
    def _state(cls, v):
        state = _STATES.get(re.sub(r"\s+state$", "", v.strip().lower()))
        if state is None:
            raise ValueError("Choose one of Nigeria's 36 states, or FCT.")
        return state


class UpdateCustomer(Input):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    display_name: Optional[str] = Field(None, min_length=2, max_length=40, description="Shown beside your designs")
    phone: Optional[str] = None
    default_address: Optional[Address] = None

    _phone = field_validator("phone")(classmethod(lambda cls, v: nigerian_phone(v)))

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if v is None:
            raise ValueError("Enter your name.")
        return v


BodyPoint = Literal["chest", "waist", "hip", "shoulder", "height", "inseam", "foot_length", "foot_width"]


class BodyProfileInput(Input):
    """The frontend's AvatarProfile. Always centimetres (feet: millimetres), whatever `unit` shows."""

    preset: Literal["man", "woman"]
    volume: Optional[float] = Field(None, ge=0, le=100)
    chest: float = Field(..., ge=50, le=200)
    waist: float = Field(..., ge=40, le=200)
    hip: float = Field(..., ge=50, le=200)
    shoulder: float = Field(..., ge=25, le=80)
    height: Optional[float] = Field(None, ge=100, le=230, description="cm")
    inseam: Optional[float] = Field(None, ge=40, le=120, description="cm")
    foot_length: Optional[float] = Field(None, ge=150, le=350, description="mm")
    foot_width: Optional[float] = Field(None, ge=60, le=140, description="mm")
    measured: List[BodyPoint] = Field(default_factory=list, description="Which were typed from a tape measure")
    unit: Literal["cm", "in"] = "cm"
    skin_tone: Literal["tone-1", "tone-2", "tone-3", "tone-4", "tone-5", "tone-6"] = "tone-3"

    _unique = field_validator("measured")(classmethod(lambda cls, v: list(dict.fromkeys(v))))


class PieceInput(Input):
    """One piece: the frontend's SelectionIds."""

    product_id: str = Field(..., max_length=64)
    colour_id: str = Field(..., max_length=64)
    size_id: str = Field(..., max_length=64)


class SavedSync(Input):
    items: List[PieceInput] = Field(..., max_length=200)
