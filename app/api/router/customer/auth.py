"""
Customer Auth Router

Registered in main.py with prefix /api/v1 -> /api/v1/auth
"""
from fastapi import APIRouter

from app.api.controller.customer.auth import (
    change_password_controller, forgot_password_controller, login_controller, logout_controller, refresh_controller,
    register_controller, resend_code_controller, reset_password_controller, token_controller, verify_email_controller,
    verify_reset_code_controller,
)

customer_auth_router = APIRouter(prefix="/auth", tags=["Customer Auth"])

customer_auth_router.add_api_route(
    "/register", endpoint=register_controller, methods=["POST"], status_code=201,
    summary="Create an account",
    description="""
Creates an account and emails a six-digit code. The account works once the code is entered.

**Body:** `name`, `email`, `password` (at least 8 characters).

**Errors:** `409 EMAIL_TAKEN`, `422` invalid fields, `429` too many tries.
""",
)

customer_auth_router.add_api_route(
    "/verify-email", endpoint=verify_email_controller, methods=["POST"],
    summary="Confirm the email with the code",
    description="**Body:** `email`, `otp`. Confirms the account and signs in. **Errors:** `400 INVALID_CODE` (wrong, expired, or tried five times).",
)

customer_auth_router.add_api_route(
    "/resend-otp", endpoint=resend_code_controller, methods=["POST"],
    summary="Send the code again",
    description="**Body:** `email`. At most once a minute. The answer is the same whether or not the account exists.",
)

customer_auth_router.add_api_route(
    "/login", endpoint=login_controller, methods=["POST"],
    summary="Sign in",
    description="""
Signs in and sets two HttpOnly cookies, so a browser has nothing to store. The tokens are also in
the reply, for apps that send `Authorization: Bearer`.

**Errors:** `401 WRONG_CREDENTIALS`, `403 EMAIL_NOT_VERIFIED` (show the code page), `429`.
""",
)

customer_auth_router.add_api_route("/token", endpoint=token_controller, methods=["POST"], include_in_schema=False)

customer_auth_router.add_api_route(
    "/refresh", endpoint=refresh_controller, methods=["POST"],
    summary="Keep the session going",
    description="Call when a request answers `401 SIGN_IN_REQUIRED`, then repeat it. Browsers send no body: the cookie is used.",
)

customer_auth_router.add_api_route(
    "/logout", endpoint=logout_controller, methods=["POST"], summary="Sign out", description="Clears the sign-in cookies.",
)

customer_auth_router.add_api_route(
    "/forgot-password", endpoint=forgot_password_controller, methods=["POST"],
    summary="Forgotten password, step 1: email a code",
    description="**Body:** `email`. The answer is the same whether or not the account exists.",
)

customer_auth_router.add_api_route(
    "/verify-reset-otp", endpoint=verify_reset_code_controller, methods=["POST"],
    summary="Forgotten password, step 2: check the code",
    description="**Body:** `email`, `otp`. Returns a `reset_token` that lasts 10 minutes and works once.",
)

customer_auth_router.add_api_route(
    "/reset-password", endpoint=reset_password_controller, methods=["POST"],
    summary="Forgotten password, step 3: choose a new one",
    description="**Body:** `reset_token`, `new_password`. Signs out every device.",
)

customer_auth_router.add_api_route(
    "/change-password", endpoint=change_password_controller, methods=["POST"],
    summary="Change password while signed in",
    description="**Body:** `current_password`, `new_password`. Signs out every other device.",
)
