"""
Emails, sent with Resend.

Set RESEND_API_KEY and RESEND_EMAIL (a sender on a domain verified in Resend). Without a key
nothing is sent; in development the code is written to the log so sign-up can still be tested.

Every send runs in the background: Resend's library is synchronous, so it is given its own
thread, and a slow or failing email never holds up or breaks the request that caused it.
"""
import asyncio
import logging
from datetime import datetime, timezone
from email.utils import formataddr, parseaddr
from pathlib import Path

import resend
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from app.utils.background import run_soon
from app.utils.settings import settings

log = logging.getLogger(__name__)

BRAND = "RackFit"
RETRY_WAITS = (2.0, 10.0)

_templates = Environment(
    loader=FileSystemLoader(Path(__file__).resolve().parent.parent / "templates" / "emails"),
    autoescape=select_autoescape(["html"]),  # Names and addresses are typed by shoppers
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def _naira(amount: float) -> str:
    """₦92,500, and kobo only when there are some."""
    return f"₦{amount:,.0f}" if float(amount).is_integer() else f"₦{amount:,.2f}"


def _phone(number: str) -> str:
    """+2348031234567 reads better as +234 803 123 4567."""
    return f"{number[:4]} {number[4:7]} {number[7:10]} {number[10:]}" if len(number) == 14 else number


_templates.filters.update(naira=_naira, phone=_phone)


def _sender() -> str:
    return formataddr((BRAND, parseaddr(settings.RESEND_EMAIL)[1]))


def render(template: str, subject: str, preheader: str, **context) -> str:
    return _templates.get_template(template).render(
        subject=subject, preheader=preheader, shop_url=settings.frontend_url,
        year=datetime.now(timezone.utc).year, **context,
    )


async def _send(kind: str, to: str, subject: str, template: str, **context) -> bool:
    """
    Tries three times. Logs the kind of email, never the address or what it says.
    Rendering happens here too, so even a broken template cannot break a payment.
    """
    if not (settings.RESEND_API_KEY and settings.RESEND_EMAIL):
        log.warning("email '%s' not sent: RESEND_API_KEY and RESEND_EMAIL are not both set", kind)
        return False
    resend.api_key = settings.RESEND_API_KEY
    # The plain text version is for screen readers, simple email apps and spam filters.
    html, plain = (render(f"{template}.{ending}", subject, context["intro"], **context) for ending in ("html", "txt"))
    message = {"from": _sender(), "to": [to], "subject": subject, "html": html, "text": plain}
    for wait in (*RETRY_WAITS, None):
        try:
            await asyncio.to_thread(resend.Emails.send, message)
            log.info("email '%s' sent", kind)
            return True
        except Exception as error:
            if wait is None:
                log.error("email '%s' could not be sent: %s", kind, type(error).__name__)
            else:
                await asyncio.sleep(wait)
    return False


def _code_email(kind: str, to: str, code: str, subject: str, **context) -> None:
    if not settings.RESEND_API_KEY and not settings.is_production:
        log.warning("DEVELOPMENT ONLY, no email key set. The %s code is %s", kind, code)
    # The code is not in the subject, so it does not show on a locked phone.
    run_soon(_send(kind, to, subject, "code", code=code, **context))


def send_verification_code(to: str, name: str, code: str, minutes: int) -> None:
    _code_email(
        "verification", to, code, "Your RackFit verification code", name=name, minutes=minutes,
        heading="Confirm your email", intro="One quick step and your RackFit account is ready.",
        steps=["Go back to the RackFit page you came from.", "Type in the 6 numbers above.", "That's it. You are signed in."],
        ignore="Didn't create an account? You can ignore this email.",
    )


def send_reset_code(to: str, name: str, code: str, minutes: int) -> None:
    _code_email(
        "password reset", to, code, "Your RackFit password reset code", name=name, minutes=minutes,
        heading="Reset your password", intro="Use the code below to choose a new one.",
        steps=["Go back to the RackFit page you came from.", "Type in the 6 numbers above.", "Choose your new password."],
        ignore="Didn't ask for this? You can ignore this email. Your password has not changed.",
    )


def _order_email(kind: str, order: dict, to: str, name: str, subject: str, **context) -> None:
    order_url = f"{settings.frontend_url}/orders/{order['id']}"
    run_soon(_send(kind, to, subject, "order", order=order, name=name, order_url=order_url, **context))


def send_order_paid(order: dict, to: str, name: str) -> None:
    _order_email(
        "order paid", order, to, name, f"Order {order['order_number']} confirmed",
        heading="Thank you for your order!", intro="Your payment went through and your order is confirmed.", steps_done=1,
        message="we are getting your order ready now. We will email you again once it has been delivered.",
        address_heading="We will deliver to",
    )


def send_order_delivered(order: dict, to: str, name: str) -> None:
    _order_email(
        "order delivered", order, to, name, f"Order {order['order_number']} delivered",
        heading="Your order has arrived", intro="We hope everything fits just right.", steps_done=3,
        message="your order has been delivered. If something is missing or not right, please tell us through our help page.",
        address_heading="Delivered to",
    )
