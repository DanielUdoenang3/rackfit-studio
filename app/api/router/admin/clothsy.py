from fastapi import APIRouter

from app.api.controller.admin.try_on import clothsy_account_controller

admin_clothsy_router = APIRouter(prefix="/clothsy", tags=["Admin Try-ons"])

admin_clothsy_router.add_api_route(
    "/account",
    endpoint=clothsy_account_controller,
    methods=["GET"],
    summary="Clothsy credits left",
    description="Reads the Clothsy account (free call): credits left and key scope.",
)
