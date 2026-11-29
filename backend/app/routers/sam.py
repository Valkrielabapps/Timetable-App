"""
POST /api/schools/{school_id}/sam - ask Sam, the in-app helper.

The browser keeps the conversation and sends it each time (nothing is
stored here); Sam answers from the help guide and, read-only, from this
school's data. See app/services/sam.py.

Sam has its own allowance rather than using the school's monthly AI actions:
a question about where a button is shouldn't use up the 10 AI actions a
school on its free period has for reading files and rules. It still counts
against the whole site's AI ceiling, so the bill stays capped.
"""
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.access import require_school_access
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import check_ai_quota, check_quota
from app.models.school import School
from app.models.user import User
from app.services import sam as sam_service

from sqlalchemy.orm import Session

router = APIRouter(prefix="/api/schools", tags=["sam"])
log = logging.getLogger(__name__)

MAX_MESSAGES = 20


class SamMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class SamIn(BaseModel):
    messages: list[SamMessage] = Field(min_length=1, max_length=40)
    # Which screen the user is on (dashboard, setup, teachers, ...).
    screen: str | None = Field(default=None, max_length=30)


@router.post("/{school_id}/sam")
def ask_sam(
    school_id: int,
    payload: SamIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Viewers can ask too (Sam only looks), and so can a locked school:
    # "how do I pay?" is a fair question when the trial has ended.
    role = require_school_access(db, current_user, school_id, min_role="viewer", allow_locked=True)
    messages = [m.model_dump() for m in payload.messages][-MAX_MESSAGES:]
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    if not messages or messages[-1]["role"] != "user":
        raise HTTPException(status_code=422, detail="The last message should be your question.")

    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="Sam isn't available right now. You can still raise a ticket.")
    check_ai_quota("sam", current_user.id, per_hour=40)
    check_quota(f"sam-school:{school_id}", limit=300, window_seconds=86400)

    school = db.get(School, school_id)
    try:
        answer = sam_service.ask(
            db, school, role, messages, screen=payload.screen, user_name=current_user.name,
        )
    except sam_service.SamUnavailable:
        raise HTTPException(
            status_code=503, detail="Sam couldn't answer just now. Try again in a minute, or raise a ticket.",
        )
    except Exception:
        # Anything unexpected: the traceback goes to the logs, the user gets
        # a sentence and the ticket button rather than a bare "500".
        log.exception("Sam failed for school %s", school_id)
        raise HTTPException(
            status_code=503, detail="Sam ran into a problem answering that. Please raise a ticket and we'll look into it.",
        )
    return {"reply": answer.reply, "ticket": answer.ticket}
