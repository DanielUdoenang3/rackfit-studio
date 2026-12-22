from fastapi import APIRouter

from app.api.controller.admin.auth import (
    activate_admin_controller, admin_login_controller, docs_token_controller, change_password_controller, create_admin_controller,
    deactivate_admin_controller, get_admin_profile_controller, list_admins_controller, refresh_token_controller,
    swagger_token_controller,
    update_admin_profile_controller,
)

admin_auth_router = APIRouter(prefix="/auth", tags=["Admin Authentication"])

admin_auth_router.add_api_route(
    "/login",
    endpoint=admin_login_controller,
    methods=["POST"],
    summary="Admin login",
    description="""
Sign in with email and password.

**Returns:** `access_token` (send as `Authorization: Bearer <token>`), `refresh_token`,
`expires_in` (seconds) and the admin's profile. A wrong email and a wrong password give the
same `401`, so emails cannot be probed.
""",
)

admin_auth_router.add_api_route(
    "/token",
    endpoint=docs_token_controller,
    methods=["POST"],
    summary="Token for the Swagger Authorize button",
    description="""
Used by the **Authorize** button on this page (OAuth2 password form: `username` = your email).
Frontends should use `POST /auth/login` instead.
""",
)

admin_auth_router.add_api_route(
    "/token",
    endpoint=swagger_token_controller,
    methods=["POST"],
    include_in_schema=False,
    summary="Token for the Swagger page",
    description="Used by the Authorize button on /docs (form fields username = email, password). Apps use /login.",
)

admin_auth_router.add_api_route(
    "/refresh",
    endpoint=refresh_token_controller,
    methods=["POST"],
    summary="Refresh the access token",
    description="Exchange a `refresh_token` for a new access token and refresh token.",
)

admin_auth_router.add_api_route(
    "/profile",
    endpoint=get_admin_profile_controller,
    methods=["GET"],
    summary="Get admin profile",
    description="**Authentication:** Admin Bearer token.",
)

admin_auth_router.add_api_route(
    "/profile",
    endpoint=update_admin_profile_controller,
    methods=["PATCH"],
    summary="Update admin profile",
    description="Update `first_name` and/or `last_name`. **Authentication:** Admin Bearer token.",
)

admin_auth_router.add_api_route(
    "/change-password",
    endpoint=change_password_controller,
    methods=["POST"],
    summary="Change password",
    description="New password: at least 10 characters. **Authentication:** Admin Bearer token.",
)

admin_auth_router.add_api_route(
    "/admins",
    endpoint=list_admins_controller,
    methods=["GET"],
    summary="List admins",
    description="**Authentication:** Super admin only.",
)

admin_auth_router.add_api_route(
    "/admins",
    endpoint=create_admin_controller,
    methods=["POST"],
    status_code=201,
    summary="Create an admin",
    description="""
Create another admin account. **Authentication:** Super admin only.

The very first super admin is created on the server with
`python -m app.scripts.create_admin`.
""",
)

admin_auth_router.add_api_route(
    "/admins/{admin_id}/activate",
    endpoint=activate_admin_controller,
    methods=["POST"],
    summary="Activate an admin",
    description="**Authentication:** Super admin only.",
)

admin_auth_router.add_api_route(
    "/admins/{admin_id}/deactivate",
    endpoint=deactivate_admin_controller,
    methods=["POST"],
    summary="Deactivate an admin",
    description="A deactivated admin cannot sign in, and existing tokens stop working. **Authentication:** Super admin only.",
)
