from fastapi import APIRouter

from app.api.controller.admin.try_on import list_try_ons_controller, try_on_stats_controller

admin_try_on_router = APIRouter(prefix="/try-ons", tags=["Admin Try-ons"])

admin_try_on_router.add_api_route(
    "",
    endpoint=list_try_ons_controller,
    methods=["GET"],
    summary="List try-ons",
    description="""
Every photo try-on, newest first. Nothing shown can identify a shopper.
Filter with `status`, `variant_id`, `date_from`, `date_to`.
""",
)

admin_try_on_router.add_api_route(
    "/stats",
    endpoint=try_on_stats_controller,
    methods=["GET"],
    summary="Try-on statistics",
    description="""
Daily series for the last `days` days (UTC): started, ready, failed, timed out, credits spent,
returned and used; failures by code; speed against the 45-second target; today's site-wide usage.
""",
)
