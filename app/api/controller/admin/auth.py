from fastapi import Depends
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.models.admin import Admin
from app.schema.admin import ChangePasswordRequest, CreateAdmin, LoginAdmin, RefreshTokenRequest, UpdateAdminProfile
from app.services import get_current_admin, get_current_super_admin
from app.services.admin.auth import (
    admin_login, admin_token_for_docs, change_admin_password, create_admin, get_admin_profile, list_admins,
    refresh_admin_token, set_admin_active, swagger_token, update_admin_profile,
)
from app.utils.database import get_db


async def admin_login_controller(data: LoginAdmin, db: Session = Depends(get_db)):
    return await admin_login(data=data, db=db)


async def docs_token_controller(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    return await admin_token_for_docs(username=form.username, password=form.password, db=db)


async def swagger_token_controller(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    return await swagger_token(email=form.username, password=form.password, db=db)


async def refresh_token_controller(data: RefreshTokenRequest, db: Session = Depends(get_db)):
    return await refresh_admin_token(refresh_token=data.refresh_token, db=db)


async def get_admin_profile_controller(current_admin: Admin = Depends(get_current_admin)):
    return await get_admin_profile(current_admin=current_admin)


async def update_admin_profile_controller(
    data: UpdateAdminProfile, db: Session = Depends(get_db), current_admin: Admin = Depends(get_current_admin)
):
    return await update_admin_profile(data=data, db=db, current_admin=current_admin)


async def change_password_controller(
    data: ChangePasswordRequest, db: Session = Depends(get_db), current_admin: Admin = Depends(get_current_admin)
):
    return await change_admin_password(data=data, db=db, current_admin=current_admin)


async def create_admin_controller(
    data: CreateAdmin, db: Session = Depends(get_db), _: Admin = Depends(get_current_super_admin)
):
    return await create_admin(data=data, db=db)


async def list_admins_controller(db: Session = Depends(get_db), _: Admin = Depends(get_current_super_admin)):
    return await list_admins(db=db)


async def activate_admin_controller(
    admin_id: str, db: Session = Depends(get_db), current_admin: Admin = Depends(get_current_super_admin)
):
    return await set_admin_active(admin_id=admin_id, is_active=True, db=db, current_admin=current_admin)


async def deactivate_admin_controller(
    admin_id: str, db: Session = Depends(get_db), current_admin: Admin = Depends(get_current_super_admin)
):
    return await set_admin_active(admin_id=admin_id, is_active=False, db=db, current_admin=current_admin)
