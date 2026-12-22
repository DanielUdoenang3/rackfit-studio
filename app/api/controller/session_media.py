from typing import Optional

from fastapi import Depends, Response
from sqlalchemy.orm import Session

from app.services import get_shopper_session, require_same_origin
from app.services.session import delete_session_cookie
from app.services.try_on import clear_session
from app.utils.database import get_db


async def clear_session_media_controller(
    response: Response,
    _: None = Depends(require_same_origin),
    session_id: Optional[str] = Depends(get_shopper_session),
    db: Session = Depends(get_db),
):
    """Forget everything from this session and delete the cookie."""
    result = await clear_session(db=db, session_id=session_id)
    if session_id:
        delete_session_cookie(response)
    return result
