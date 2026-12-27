"""
Customer accounts: register, confirm the email with a code, sign in, refresh, forgotten password.

The same flow as Vicsmall: a code by email, exchanged for a short-lived reset token, exchanged
for a new password. Codes are six digits, last ten minutes, allow five tries and are stored only
as a keyed digest.
"""
import asyncio
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Response, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from uuid_extensions import uuid7

from app.models.customer import Customer, CustomerOtp
from app.schema.customer import (
    ChangeCustomerPassword, EmailOnly, LoginCustomer, RegisterCustomer, ResetPassword, VerifyCode,
)
from app.services import email as mail
from app.services.customer.cookies import clear_sign_in_cookies, set_sign_in_cookies
from app.services.customer.profile import serialize_customer
from app.utils.cache import Cache
from app.utils.custom_response import error_response, success_response
from app.utils.pass_hash import hash_password, verify_password
from app.utils.rate_limit import limit, too_many
from app.utils.settings import settings
from app.utils.token import (
    create_customer_access_token, create_customer_refresh_token, create_password_reset_token, decode_customer_token,
)

CODE_MINUTES = 10
CODE_TRIES = 5
RESEND_SECONDS = 60
HOUR = 3600

VERIFY, RESET = "verify_email", "reset_password"

# Used to spend the same time on unknown emails as on wrong passwords.
_DUMMY_HASH = hash_password("not-a-real-password-for-timing")


def _find(db: Session, email: str) -> Optional[Customer]:
    return db.execute(select(Customer).where(Customer.email == email)).scalar_one_or_none()


def _email_key(email: str) -> str:
    """So addresses do not appear in the cache."""
    return hmac.new(settings.SESSION_SECRET.encode(), f"email:{email}".encode(), hashlib.sha256).hexdigest()[:32]


def _digest(otp_id: str, purpose: str, code: str) -> str:
    return hmac.new(settings.SESSION_SECRET.encode(), f"otp:{otp_id}:{purpose}:{code}".encode(), hashlib.sha256).hexdigest()


# ─── Codes ──────────────────────────────────────────────────────────────────────

async def _may_send_code(cache: Cache, email: str, purpose: str) -> None:
    key = f"{purpose}:{_email_key(email)}"
    await limit(cache, f"code-hour:{key}", 6, HOUR, "Too many codes requested. Please try again in an hour.")
    if not await cache.acquire(f"code-wait:{key}", RESEND_SECONDS):
        raise too_many("A code was just sent. Wait a minute before asking for another.", RESEND_SECONDS)


def _new_code(db: Session, customer: Customer, purpose: str) -> str:
    """Creates a code and ends any earlier one. The caller commits, then sends it."""
    now = datetime.now(timezone.utc)
    db.execute(
        update(CustomerOtp)
        .where(CustomerOtp.customer_id == customer.id, CustomerOtp.purpose == purpose, CustomerOtp.used_at.is_(None))
        .values(used_at=now)
    )
    code = f"{secrets.randbelow(1_000_000):06d}"
    otp_id = str(uuid7())
    db.add(CustomerOtp(
        id=otp_id, customer_id=customer.id, purpose=purpose, code_digest=_digest(otp_id, purpose, code),
        expires_at=now + timedelta(minutes=CODE_MINUTES),
    ))
    return code


def _use_code(db: Session, customer: Optional[Customer], purpose: str, code: str) -> None:
    """
    Accepts a code once, or answers 400. The try is counted in the same statement that checks the
    limit, before the code is compared, so sending many guesses at once gains nothing.
    """
    now = datetime.now(timezone.utc)
    row = None
    if customer is not None:
        row = db.execute(
            update(CustomerOtp)
            .where(
                CustomerOtp.customer_id == customer.id, CustomerOtp.purpose == purpose,
                CustomerOtp.used_at.is_(None), CustomerOtp.expires_at > now, CustomerOtp.attempts < CODE_TRIES,
            )
            .values(attempts=CustomerOtp.attempts + 1)
            .returning(CustomerOtp.id, CustomerOtp.code_digest)
        ).first()
        db.commit()
    if row is not None and hmac.compare_digest(row.code_digest, _digest(row.id, purpose, code)):
        used = db.execute(
            update(CustomerOtp).where(CustomerOtp.id == row.id, CustomerOtp.used_at.is_(None))
            .values(used_at=now).returning(CustomerOtp.id)
        ).first()
        if used:
            return  # The caller commits
    db.rollback()
    error_response(
        status_code=status.HTTP_400_BAD_REQUEST, message="That code is wrong or has expired. Ask for a new one.",
        data={"code": "INVALID_CODE"},
    )


# ─── Signing in ─────────────────────────────────────────────────────────────────

def _sign_in(customer: Customer, response: Response) -> dict:
    access = create_customer_access_token(customer.id, customer.token_version)
    refresh = create_customer_refresh_token(customer.id, customer.token_version)
    set_sign_in_cookies(response, access, refresh)
    return {
        "access_token": access, "refresh_token": refresh, "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRES_IN, "customer": serialize_customer(customer),
    }


async def register(data: RegisterCustomer, db: Session, cache: Cache, client_fp: str):
    await limit(cache, f"register:{client_fp}", 10, HOUR)
    customer = _find(db, data.email)
    if customer is not None and customer.email_verified:
        return error_response(
            status_code=status.HTTP_409_CONFLICT, message="An account with this email already exists. Sign in instead.",
            data={"code": "EMAIL_TAKEN"},
        )
    await _may_send_code(cache, data.email, VERIFY)
    hashed = await asyncio.to_thread(hash_password, data.password)

    if customer is None:
        customer = Customer(name=data.name, email=data.email, hashed_password=hashed, email_verified=False, token_version=1)
        db.add(customer)
    else:  # Never confirmed, so nobody owns it yet: start again with the new details
        customer.name, customer.hashed_password = data.name, hashed
    try:
        db.flush()
        code = _new_code(db, customer, VERIFY)
        db.commit()
    except IntegrityError:  # Two sign-ups with the same email at the same moment
        db.rollback()
        return error_response(
            status_code=status.HTTP_409_CONFLICT, message="An account with this email already exists. Sign in instead.",
            data={"code": "EMAIL_TAKEN"},
        )
    mail.send_verification_code(customer.email, customer.public_name, code, CODE_MINUTES)
    return success_response(
        status_code=status.HTTP_201_CREATED, message="Account created. Enter the code we sent to your email.",
        data={"email": customer.email, "code_expires_in": CODE_MINUTES * 60, "resend_after": RESEND_SECONDS},
    )


async def verify_email(data: VerifyCode, db: Session, cache: Cache, client_fp: str, response: Response):
    await limit(cache, f"verify:{client_fp}", 30, HOUR)
    customer = _find(db, data.email)
    _use_code(db, customer, VERIFY, data.otp)
    customer.email_verified = True
    customer.last_login = datetime.now(timezone.utc)
    db.commit()
    db.refresh(customer)
    return success_response(
        status_code=status.HTTP_200_OK, message="Email confirmed. You are signed in.", data=_sign_in(customer, response)
    )


async def resend_code(data: EmailOnly, db: Session, cache: Cache, client_fp: str):
    """The answer is the same whether or not the account exists, so emails cannot be probed."""
    await limit(cache, f"resend:{client_fp}", 20, HOUR)
    await _may_send_code(cache, data.email, VERIFY)
    customer = _find(db, data.email)
    if customer is not None and not customer.email_verified:
        code = _new_code(db, customer, VERIFY)
        db.commit()
        mail.send_verification_code(customer.email, customer.public_name, code, CODE_MINUTES)
    return success_response(
        status_code=status.HTTP_200_OK, message="If that account is waiting to be confirmed, a new code is on its way.",
        data={"code_expires_in": CODE_MINUTES * 60, "resend_after": RESEND_SECONDS},
    )


async def _check_password(email: str, password: str, db: Session, cache: Cache, client_fp: str) -> Customer:
    attempts = f"login:{client_fp}:{_email_key(email)}"
    await limit(cache, f"login-all:{client_fp}", 60, 900)
    await limit(cache, attempts, 10, 900, "Too many sign-in attempts. Please wait 15 minutes, or reset your password.")
    customer = _find(db, email)
    # Same answer for an unknown email and a wrong password, so emails cannot be probed.
    good = await asyncio.to_thread(verify_password, password, customer.hashed_password if customer else _DUMMY_HASH)
    if customer is None or not good:
        error_response(
            status_code=status.HTTP_401_UNAUTHORIZED, message="Wrong email or password.", data={"code": "WRONG_CREDENTIALS"}
        )
    if not customer.email_verified:
        error_response(
            status_code=status.HTTP_403_FORBIDDEN, message="Confirm your email first. Enter the code we sent you.",
            data={"code": "EMAIL_NOT_VERIFIED", "email": customer.email},
        )
    await cache.delete(f"limit:{attempts}")
    customer.last_login = datetime.now(timezone.utc)
    db.commit()
    db.refresh(customer)
    return customer


async def login(data: LoginCustomer, db: Session, cache: Cache, client_fp: str, response: Response):
    customer = await _check_password(data.email, data.password, db, cache, client_fp)
    return success_response(status_code=status.HTTP_200_OK, message="Signed in.", data=_sign_in(customer, response))


async def swagger_token(email: str, password: str, db: Session, cache: Cache, client_fp: str):
    """For the Swagger "Authorize" button only: OAuth2 fixes this reply's shape, so no envelope."""
    customer = await _check_password(email.strip().lower(), password, db, cache, client_fp)
    return {"access_token": create_customer_access_token(customer.id, customer.token_version), "token_type": "bearer"}


async def refresh(refresh_token: Optional[str], db: Session, response: Response):
    payload = decode_customer_token(refresh_token, "refresh") if refresh_token else None
    customer = db.get(Customer, payload["sub"]) if payload else None
    if customer is None or customer.token_version != payload["ver"]:
        return error_response(
            status_code=status.HTTP_401_UNAUTHORIZED, message="Your session has ended. Sign in again.",
            data={"code": "SIGN_IN_REQUIRED"},
        )
    return success_response(status_code=status.HTTP_200_OK, message="Session refreshed.", data=_sign_in(customer, response))


async def logout(response: Response):
    clear_sign_in_cookies(response)
    return success_response(status_code=status.HTTP_200_OK, message="Signed out.")


# ─── Passwords ──────────────────────────────────────────────────────────────────

async def forgot_password(data: EmailOnly, db: Session, cache: Cache, client_fp: str):
    await limit(cache, f"forgot:{client_fp}", 20, HOUR)
    await _may_send_code(cache, data.email, RESET)
    customer = _find(db, data.email)
    if customer is not None:
        code = _new_code(db, customer, RESET)
        db.commit()
        mail.send_reset_code(customer.email, customer.public_name, code, CODE_MINUTES)
    return success_response(
        status_code=status.HTTP_200_OK, message="If that email has an account, a code is on its way.",
        data={"code_expires_in": CODE_MINUTES * 60, "resend_after": RESEND_SECONDS},
    )


async def verify_reset_code(data: VerifyCode, db: Session, cache: Cache, client_fp: str):
    await limit(cache, f"verify:{client_fp}", 30, HOUR)
    customer = _find(db, data.email)
    _use_code(db, customer, RESET, data.otp)
    db.commit()
    return success_response(
        status_code=status.HTTP_200_OK, message="Code accepted. Choose a new password.",
        data={"reset_token": create_password_reset_token(customer.id, customer.token_version), "expires_in": 600},
    )


def _set_password(db: Session, customer_id: str, version: int, **values) -> bool:
    """Raises token_version in the same statement, so every device is signed out and a token works once."""
    row = db.execute(
        update(Customer).where(Customer.id == customer_id, Customer.token_version == version)
        .values(token_version=Customer.token_version + 1, **values).returning(Customer.id)
    ).first()
    db.commit()
    return row is not None


async def reset_password(data: ResetPassword, db: Session):
    payload = decode_customer_token(data.reset_token, "reset")
    if payload is not None:
        hashed = await asyncio.to_thread(hash_password, data.new_password)
        # Reading the emailed code also proves the address is theirs.
        if _set_password(db, payload["sub"], payload["ver"], hashed_password=hashed, email_verified=True):
            return success_response(status_code=status.HTTP_200_OK, message="Password changed. Sign in with your new password.")
    return error_response(
        status_code=status.HTTP_400_BAD_REQUEST, message="This reset has expired. Start again.", data={"code": "RESET_EXPIRED"}
    )


async def change_password(data: ChangeCustomerPassword, db: Session, cache: Cache, customer: Customer, response: Response):
    await limit(cache, f"change-password:{customer.id}", 10, HOUR)
    if not await asyncio.to_thread(verify_password, data.current_password, customer.hashed_password):
        return error_response(
            status_code=status.HTTP_400_BAD_REQUEST, message="Your current password is wrong.", data={"code": "WRONG_CREDENTIALS"}
        )
    hashed = await asyncio.to_thread(hash_password, data.new_password)
    _set_password(db, customer.id, customer.token_version, hashed_password=hashed)
    db.refresh(customer)
    return success_response(
        status_code=status.HTTP_200_OK, message="Password changed. Other devices have been signed out.",
        data=_sign_in(customer, response),
    )
