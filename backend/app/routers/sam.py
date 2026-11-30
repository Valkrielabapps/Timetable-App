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
from app.services import sam_actions

from sqlalchemy.orm import Session

router = APIRouter(prefix="/api/schools", tags=["sam"])
log = logging.getLogger(__name__)

# The last this-many messages go to Sam word for word; anything older is kept
# as a short record (see _earlier), so a long chat keeps its thread.
MAX_MESSAGES = 30


class SamMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class RecentImport(BaseModel):
    """What the app showed for the user's latest upload, so Sam can explain
    it from the real messages rather than guess."""
    what: str = Field(max_length=80)
    file: str | None = Field(default=None, max_length=200)
    stage: Literal["reading", "preview", "saving", "saved"] = "reading"
    ok: bool = True
    error: str | None = Field(default=None, max_length=1500)
    notes: list[str] = Field(default_factory=list, max_length=40)
    minutes_ago: int | None = Field(default=None, ge=0, le=100000)


class Attachment(BaseModel):
    name: str = Field(max_length=200)
    type: str | None = Field(default=None, max_length=100)
    size: int | None = Field(default=None, ge=0)


class SamIn(BaseModel):
    messages: list[SamMessage] = Field(min_length=1, max_length=200)
    # Which screen the user is on (dashboard, setup, teachers, ...).
    screen: str | None = Field(default=None, max_length=30)
    recent_import: RecentImport | None = None
    # The language to reply in ("en" for now; see app/services/sam_language.py).
    language: str | None = Field(default=None, max_length=5)
    # A file attached to the latest message: its name and type only.
    attachment: Attachment | None = None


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
    everything = [m.model_dump() for m in payload.messages]
    messages = everything[-MAX_MESSAGES:]
    earlier = _earlier(everything[:-MAX_MESSAGES])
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
            recent_import=_trimmed(payload.recent_import), user=current_user,
            attachment=payload.attachment.model_dump() if payload.attachment else None,
            earlier=earlier, language=payload.language,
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
    return {"reply": answer.reply, "ticket": answer.ticket, "actions": answer.actions,
            "open_import": answer.open_import, "choices": answer.choices,
            "notes_changed": answer.notes_changed, "refs": answer.refs, "sources": answer.sources,
            "buttons": answer.buttons, "blocked": answer.blocked}


def _trimmed(imp: RecentImport | None) -> dict | None:
    if imp is None:
        return None
    d = imp.model_dump(exclude_none=True)
    d["notes"] = [n[:300] for n in d.get("notes", [])][:40]
    return d


@router.get("/{school_id}/sam/next")
def sam_next_step(
    school_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The one next step for this school, for the card at the top of Sam's
    panel. Counts only - no AI, so it costs nothing to show."""
    require_school_access(db, current_user, school_id, min_role="viewer", allow_locked=True)
    school = db.get(School, school_id)
    out = sam_service.next_steps(db, school)
    # What the chat is about, for its header: the school and its timetable.
    cur = sam_service._current(db, school)
    out["school"] = school.name
    out["timetable"] = {"label": sam_service._version_name(cur), "status": cur.status} if cur else None
    return out


class ActionIn(BaseModel):
    token: str = Field(min_length=10, max_length=20000)


@router.post("/{school_id}/sam/actions/confirm")
def confirm_sam_action(
    school_id: int,
    payload: ActionIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Carry out a change Sam proposed and the admin confirmed."""
    require_school_access(db, current_user, school_id, min_role="admin")
    kind, data = sam_actions.read_token(payload.token, school_id, current_user.id)
    if kind == "undo":
        raise HTTPException(status_code=400, detail="That's an undo, not a change.")
    check_quota(f"sam-action:{current_user.id}", limit=120, window_seconds=3600)
    result = sam_actions.execute(db, db.get(School, school_id), current_user, kind, data)
    log.info("Sam action %s done for school %s by user %s", kind, school_id, current_user.id)
    return result


@router.post("/{school_id}/sam/actions/undo")
def undo_sam_action(
    school_id: int,
    payload: ActionIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Put back a change Sam made, while the undo is still fresh."""
    require_school_access(db, current_user, school_id, min_role="admin")
    kind, data = sam_actions.read_token(payload.token, school_id, current_user.id)
    if kind != "undo":
        raise HTTPException(status_code=400, detail="That isn't an undo.")
    result = sam_actions.undo(db, db.get(School, school_id), current_user, data)
    log.info("Sam undo %s for school %s by user %s", data.get("op"), school_id, current_user.id)
    return result


def _earlier(older: list[dict]) -> str | None:
    """The start of a long chat, kept short: what they asked, and how each
    change card ended. No AI call - just their own words, trimmed."""
    if not older:
        return None
    lines = []
    for m in older:
        text = " ".join(m["content"].split())
        if m["role"] == "user":
            lines.append("They asked: " + text[:160])
        else:
            cards = [ln for ln in m["content"].splitlines() if ln.startswith("[Card ")]
            lines += cards[:3]
    return "\n".join(lines[-40:])[:4000] or None


@router.get("/{school_id}/sam/notes")
def list_sam_notes(
    school_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """What Sam remembers about this school (things told in earlier chats)."""
    require_school_access(db, current_user, school_id, min_role="viewer", allow_locked=True)
    from app.services import sam_memory
    return [{"id": n.id, "text": n.text, "created_at": n.created_at} for n in sam_memory.notes(db, school_id)]


@router.delete("/{school_id}/sam/notes/{note_id}", status_code=204)
def delete_sam_note(
    school_id: int,
    note_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_school_access(db, current_user, school_id, min_role="admin", allow_locked=True)
    from app.services import sam_memory
    res = sam_memory.forget(db, school_id, note_id)
    if not res.get("forgotten"):
        raise HTTPException(status_code=404, detail="That note isn't there.")


class FeedbackIn(BaseModel):
    helpful: bool
    # wrong | unclear | not_helpful | other (only when not helpful)
    reason: str | None = Field(default=None, max_length=20)
    comment: str | None = Field(default=None, max_length=1000)
    question: str = Field(default="", max_length=2000)
    reply: str = Field(default="", max_length=4000)
    screen: str | None = Field(default=None, max_length=30)


_REASONS = {"wrong": "Wrong", "unclear": "Unclear", "not_helpful": "Didn't help", "other": "Other"}


@router.post("/{school_id}/sam/feedback", status_code=204)
def sam_feedback(
    school_id: int,
    payload: FeedbackIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A thumbs up or down on one of Sam's answers. A down goes to the admin
    page's Problems list (kind sam_feedback) with the question and the
    answer, so wrong or unclear answers can be fixed in the guide."""
    require_school_access(db, current_user, school_id, min_role="viewer", allow_locked=True)
    check_quota(f"sam-feedback:{current_user.id}", limit=60, window_seconds=3600)
    if payload.helpful:
        log.info("Sam answer marked helpful (school %s)", school_id)
        return
    from app.services import problem_log
    why = _REASONS.get(payload.reason or "", "Not helpful")
    question = " ".join(payload.question.split())[:150]
    problem_log.record(
        "sam_feedback", f"{why}: {question}" if question else why, school_id=school_id, user_id=current_user.id,
        detail={"reason": payload.reason, "comment": (payload.comment or "").strip() or None,
                "question": payload.question, "reply": payload.reply, "screen": payload.screen},
    )
