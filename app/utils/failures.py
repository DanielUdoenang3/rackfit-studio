"""
Try-on error catalogue.

Every try-on error is sent in the same envelope as error_response():

    {
        "status": "failure",
        "status_code": 429,
        "message": "Too many try-ons at once. Wait a moment and try again.",
        "data": {"code": "RATE_LIMITED", "retryable": true, "retry_after_seconds": 24}
    }

The messages come word for word from the frontend's src/domain/try-on/failures.ts,
because the site shows them to shoppers exactly as sent. SESSION_REQUIRED is the exception: the
code is unchanged, but photo try-on now needs a customer account, so its message says to sign in.
"""
from dataclasses import dataclass
from typing import Dict, Optional

from fastapi import HTTPException


@dataclass(frozen=True)
class FailureInfo:
    status_code: int
    retryable: bool
    message: str


FAILURES: Dict[str, FailureInfo] = {
    "INVALID_REQUEST": FailureInfo(400, False, "That request was incomplete. Choose your photo again."),
    "CONSENT_REQUIRED": FailureInfo(403, False, "Confirm you are an adult and have the right to use this photo before sending it."),
    "UNSUPPORTED_IMAGE": FailureInfo(415, False, "That file could not be read as a photo. Use a JPEG or PNG."),
    "IMAGE_TOO_LARGE": FailureInfo(413, False, "That photo is over 4 MB. Choose a smaller one."),
    "IMAGE_TOO_SMALL": FailureInfo(422, False, "That photo is too small to work with. Use one at least 320 pixels wide."),
    "PHOTO_REJECTED": FailureInfo(422, False, "The photo was not accepted. Use a clear, well-lit photo of one adult facing the camera."),
    "GARMENT_REJECTED": FailureInfo(422, False, "This garment image was not accepted. Try another piece."),
    "PRODUCT_UNAVAILABLE": FailureInfo(422, False, "Photo try-on is not offered for this piece."),
    "SESSION_REQUIRED": FailureInfo(401, False, "Sign in to try pieces on your photo."),
    "FORBIDDEN": FailureInfo(403, False, "That request came from somewhere else and was blocked."),
    "NOT_FOUND": FailureInfo(404, False, "That try-on is no longer here."),
    "RATE_LIMITED": FailureInfo(429, True, "Too many try-ons at once. Wait a moment and try again."),
    "QUOTA_REACHED": FailureInfo(429, False, "You have used all the photo try-ons for today. The avatar still works."),
    "PROVIDER_NOT_CONFIGURED": FailureInfo(503, False, "Photo try-on is not connected on this site yet. Use the avatar to compare sizes."),
    "PROVIDER_OUT_OF_CREDITS": FailureInfo(503, False, "Photo try-on has run out of credits. Use the avatar to compare sizes."),
    "PROVIDER_UNAVAILABLE": FailureInfo(502, True, "The try-on service did not answer. Try again in a moment."),
    "GENERATION_FAILED": FailureInfo(502, True, "The try-on did not finish, and it did not count against your limit. Try again, or use a different photo."),
    "TIMED_OUT": FailureInfo(504, True, "The try-on took too long, so we stopped waiting. Try again, or compare sizes on the avatar."),
    "EXPIRED": FailureInfo(410, True, "This result has expired. Run it again to see it."),
    "INTERNAL": FailureInfo(500, True, "Something went wrong on our side. Try again in a moment."),
}


class Failure(HTTPException):
    """A try-on error. Raise it anywhere; main.py turns it into the failure envelope."""

    def __init__(self, code: str, retry_after_seconds: Optional[int] = None):
        if code not in FAILURES:
            code = "INTERNAL"
        info = FAILURES[code]
        self.code = code
        self.retryable = info.retryable
        self.retry_after_seconds = retry_after_seconds
        headers = {"Retry-After": str(retry_after_seconds)} if retry_after_seconds else None
        super().__init__(status_code=info.status_code, detail=failure_envelope(code, retry_after_seconds), headers=headers)


def failure_object(code: str) -> dict:
    """The failure object kept on a job: {code, message, retryable}."""
    info = FAILURES.get(code, FAILURES["INTERNAL"])
    return {"code": code, "message": info.message, "retryable": info.retryable}


def failure_envelope(code: str, retry_after_seconds: Optional[int] = None) -> dict:
    info = FAILURES.get(code, FAILURES["INTERNAL"])
    data = {"code": code, "retryable": info.retryable}
    if retry_after_seconds:
        data["retry_after_seconds"] = retry_after_seconds
    return {"status": "failure", "status_code": info.status_code, "message": info.message, "data": data}
