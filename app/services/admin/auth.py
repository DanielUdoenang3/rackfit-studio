from datetime import datetime, timezone

from fastapi import status
from sqlalchemy.orm import Session

from app.utils.dates import utc
from app.models.admin import Admin
from app.schema.admin import ChangePasswordRequest, CreateAdmin, LoginAdmin, UpdateAdminProfile
from app.utils.custom_response import error_response, success_response
from app.utils.pass_hash import hash_password, verify_password
from app.utils.settings import settings
from app.utils.token import create_access_token, create_refresh_token, decode_refresh_token

# Used to spend the same time on unknown emails as on wrong passwords.
_DUMMY_HASH = hash_password("not-a-real-password-for-timing")


def serialize_admin(admin: Admin) -> dict:
    return {
        "id": admin.id,
        "email": admin.email,
        "first_name": admin.first_name,
        "last_name": admin.last_name,
        "is_super_admin": admin.is_super_admin,
        "is_active": admin.is_active,
        "last_login": utc(admin.last_login),
        "created_at": utc(admin.created_at),
        "updated_at": utc(admin.updated_at),
    }


def _tokens(admin: Admin) -> dict:
    return {
        "access_token": create_access_token(data={"email": admin.email}),
        "refresh_token": create_refresh_token(data={"email": admin.email}),
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRES_IN,
    }


async def admin_login(data: LoginAdmin, db: Session):
    email = data.email.lower().strip()
    admin = db.query(Admin).filter(Admin.email == email).first()

    # Same answer for an unknown email and a wrong password, so emails cannot be probed.
    if admin is None:
        verify_password(data.password, _DUMMY_HASH)
        return error_response(status_code=status.HTTP_401_UNAUTHORIZED, message="Invalid email or password.")
    if not verify_password(data.password, admin.hashed_password):
        return error_response(status_code=status.HTTP_401_UNAUTHORIZED, message="Invalid email or password.")
    if not admin.is_active:
        return error_response(
            status_code=status.HTTP_403_FORBIDDEN,
            message="Your account has been deactivated. Please contact a super admin.",
        )

    admin.last_login = datetime.now(timezone.utc)
    db.commit()
    db.refresh(admin)

    return success_response(
        status_code=status.HTTP_200_OK,
        message="Login successful.",
        data={**_tokens(admin), "admin": serialize_admin(admin)},
    )


async def admin_token_for_docs(username: str, password: str, db: Session):
    """
    OAuth2 password flow for the Swagger "Authorize" button only. OAuth2 requires a flat
    {"access_token", "token_type"} reply, so this one does not use the envelope.
    """
    admin = db.query(Admin).filter(Admin.email == username.lower().strip()).first()
    if admin is None or not verify_password(password, admin.hashed_password) or not admin.is_active:
        if admin is None:
            verify_password(password, _DUMMY_HASH)
        return error_response(status_code=status.HTTP_401_UNAUTHORIZED, message="Invalid email or password.")
    return {"access_token": create_access_token(data={"email": admin.email}), "token_type": "bearer"}


async def swagger_token(email: str, password: str, db: Session):
    """
    For the Swagger page's "Authorize" button only. OAuth2 requires this exact reply shape
    (access_token and token_type at the top level), so it does not use the envelope.
    """
    admin = db.query(Admin).filter(Admin.email == email.lower().strip()).first()
    if admin is None:
        verify_password(password, _DUMMY_HASH)
    if admin is None or not admin.is_active or not verify_password(password, admin.hashed_password):
        return error_response(status_code=status.HTTP_401_UNAUTHORIZED, message="Invalid email or password.")
    return {"access_token": create_access_token(data={"email": admin.email}), "token_type": "bearer"}


async def refresh_admin_token(refresh_token: str, db: Session):
    payload = decode_refresh_token(refresh_token)
    admin = None
    if payload and payload.get("email"):
        admin = db.query(Admin).filter(Admin.email == payload["email"], Admin.is_active.is_(True)).first()
    if admin is None:
        return error_response(status_code=status.HTTP_401_UNAUTHORIZED, message="Invalid or expired refresh token.")
    return success_response(status_code=status.HTTP_200_OK, message="Token refreshed.", data=_tokens(admin))


async def get_admin_profile(current_admin: Admin):
    return success_response(
        status_code=status.HTTP_200_OK, message="Profile retrieved successfully.", data=serialize_admin(current_admin)
    )


async def update_admin_profile(data: UpdateAdminProfile, db: Session, current_admin: Admin):
    for field, value in data.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(current_admin, field, value.strip())
    db.commit()
    db.refresh(current_admin)
    return success_response(
        status_code=status.HTTP_200_OK, message="Profile updated successfully.", data=serialize_admin(current_admin)
    )


async def change_admin_password(data: ChangePasswordRequest, db: Session, current_admin: Admin):
    if not verify_password(data.current_password, current_admin.hashed_password):
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="Current password is incorrect.")
    if data.new_password != data.confirm_new_password:
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="New passwords do not match.")
    current_admin.hashed_password = hash_password(data.new_password)
    db.commit()
    return success_response(status_code=status.HTTP_200_OK, message="Password changed successfully.")


def create_admin_record(data: CreateAdmin, db: Session) -> Admin:
    """Shared by the API (super admins) and the create_admin script."""
    email = data.email.lower().strip()
    if db.query(Admin).filter(Admin.email == email).first():
        raise ValueError("An admin with this email already exists.")
    admin = Admin(
        first_name=data.first_name.strip(),
        last_name=data.last_name.strip(),
        email=email,
        hashed_password=hash_password(data.password),
        is_super_admin=data.is_super_admin,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


async def create_admin(data: CreateAdmin, db: Session):
    try:
        admin = create_admin_record(data, db)
    except ValueError as error:
        return error_response(status_code=status.HTTP_409_CONFLICT, message=str(error))
    return success_response(
        status_code=status.HTTP_201_CREATED, message="Admin created successfully.", data=serialize_admin(admin)
    )


async def list_admins(db: Session):
    admins = db.query(Admin).order_by(Admin.created_at).all()
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Admins retrieved successfully.",
        data={"admins": [serialize_admin(a) for a in admins], "total": len(admins)},
    )


async def set_admin_active(admin_id: str, is_active: bool, db: Session, current_admin: Admin):
    admin = db.get(Admin, admin_id)
    if admin is None:
        return error_response(status_code=status.HTTP_404_NOT_FOUND, message="Admin not found.")
    if admin.id == current_admin.id:
        return error_response(status_code=status.HTTP_400_BAD_REQUEST, message="You cannot deactivate yourself.")
    admin.is_active = is_active
    db.commit()
    db.refresh(admin)
    return success_response(
        status_code=status.HTTP_200_OK,
        message="Admin activated." if is_active else "Admin deactivated.",
        data=serialize_admin(admin),
    )
