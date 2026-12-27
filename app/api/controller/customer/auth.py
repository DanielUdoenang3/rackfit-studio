from fastapi import Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.schema.customer import (
    ChangeCustomerPassword, EmailOnly, LoginCustomer, RefreshCustomerToken, RegisterCustomer, ResetPassword, VerifyCode,
)
from app.services import get_client_fingerprint, get_current_customer
from app.services.customer import auth
from app.services.customer.cookies import read_refresh_cookie
from app.utils.cache import Cache, get_cache
from app.utils.database import get_db


async def register_controller(
    data: RegisterCustomer, client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.register(data=data, db=db, cache=cache, client_fp=client_fp)


async def verify_email_controller(
    data: VerifyCode, response: Response, client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.verify_email(data=data, db=db, cache=cache, client_fp=client_fp, response=response)


async def resend_code_controller(
    data: EmailOnly, client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.resend_code(data=data, db=db, cache=cache, client_fp=client_fp)


async def login_controller(
    data: LoginCustomer, response: Response, client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.login(data=data, db=db, cache=cache, client_fp=client_fp, response=response)


async def token_controller(
    form: OAuth2PasswordRequestForm = Depends(), client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.swagger_token(form.username, form.password, db=db, cache=cache, client_fp=client_fp)


async def refresh_controller(
    request: Request, response: Response, data: RefreshCustomerToken | None = None, db: Session = Depends(get_db)
):
    token = (data.refresh_token if data else None) or read_refresh_cookie(request)
    return await auth.refresh(token, db=db, response=response)


async def logout_controller(response: Response):
    return await auth.logout(response)


async def forgot_password_controller(
    data: EmailOnly, client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.forgot_password(data=data, db=db, cache=cache, client_fp=client_fp)


async def verify_reset_code_controller(
    data: VerifyCode, client_fp: str = Depends(get_client_fingerprint),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.verify_reset_code(data=data, db=db, cache=cache, client_fp=client_fp)


async def reset_password_controller(data: ResetPassword, db: Session = Depends(get_db)):
    return await auth.reset_password(data=data, db=db)


async def change_password_controller(
    data: ChangeCustomerPassword, response: Response, customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db), cache: Cache = Depends(get_cache),
):
    return await auth.change_password(data=data, db=db, cache=cache, customer=customer, response=response)
