"""
Sam's records on the server: the action log, one-time cards, and usage.

What is kept, and why (see docs/SAM.md):
- SamAction: every change applied or undone through Sam, with who, when,
  the card's own words (emails removed) and the timetable version in use.
  Its unique token_id makes each card and each Undo usable once, so a
  double click, a retry after a dropped connection or a second tab can't
  apply a change twice. Kept 365 days.
- SamUsage: per school per day - questions, AI tokens, lookups, cards,
  changes applied, and failures counted apart (the AI service, Sam's
  lookups, the changes themselves). Kept 400 days.
- Conversations are not stored here. They live in the user's browser,
  per school; the school's saved data and timetables are the record.

Writes happen on their own session and never fail the request they
belong to, like app/services/problem_log.py.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import SessionLocal

log = logging.getLogger(__name__)

ACTION_DAYS = 365
USAGE_DAYS = 400
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _clean(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    return _EMAIL.sub("[email]", str(text))[:limit]


# --- one-time cards and the action log ---------------------------------------------

def claim(db: Session, school_id: int, user_id: int, claims: dict, op: str, timetable_id: int | None):
    """Take a card's one-time id before acting on it. Returns (row, previous
    result): previous result is set when this exact card was already applied,
    so the caller returns it instead of acting again."""
    from app.models.school import SamAction
    jti = claims.get("jti")
    if not jti:
        raise HTTPException(status_code=400, detail="That confirmation is from an older version. Ask Sam again.")
    done = db.query(SamAction).filter(SamAction.token_id == jti).first()
    if done is not None:
        if done.status == "applied":
            return done, (done.result or {}) | {"repeated": True}
        if done.status == "running":
            raise HTTPException(status_code=409, detail="That change is already being made.")
        # Failed before: nothing was applied, so it may be tried again.
        done.status = "running"
        db.commit()
        return done, None
    row = SamAction(
        school_id=school_id, user_id=user_id, token_id=jti, kind=str(claims.get("kind"))[:32], op=op,
        status="running", title=_clean(claims.get("t"), 200),
        summary=_clean("\n".join(claims.get("c") or []), 2000), timetable_id=timetable_id,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That change is already being made.") from None
    return row, None


def finish(db: Session, row, ok: bool, result: dict | str | None) -> None:
    try:
        row.status = "applied" if ok else "failed"
        if isinstance(result, dict):
            row.result = {k: v for k, v in result.items() if k != "undo_token"} | (
                {"undo_token": result.get("undo_token")} if result.get("undo_token") else {})
        else:
            row.result = {"message": _clean(result, 500)}
        db.commit()
        _prune_actions(db)
    except Exception:  # noqa: BLE001
        log.exception("could not record Sam action %s", getattr(row, "id", None))
        db.rollback()


def _prune_actions(db: Session) -> None:
    from app.models.school import SamAction
    cutoff = datetime.now(timezone.utc) - timedelta(days=ACTION_DAYS)
    db.query(SamAction).filter(SamAction.created_at < cutoff).delete(synchronize_session=False)
    db.commit()


def recent_actions(db: Session, school_id: int | None = None, limit: int = 50) -> list[dict]:
    from app.models.school import SamAction
    q = db.query(SamAction)
    if school_id is not None:
        q = q.filter(SamAction.school_id == school_id)
    return [
        {"id": a.id, "school_id": a.school_id, "user_id": a.user_id, "kind": a.kind, "op": a.op, "status": a.status,
         "title": a.title, "summary": a.summary, "message": (a.result or {}).get("message"),
         "timetable_id": a.timetable_id, "created_at": a.created_at}
        for a in q.order_by(SamAction.id.desc()).limit(limit)
    ]


# --- usage -----------------------------------------------------------------------------

def count(school_id: int, **amounts: int) -> None:
    """Add to today's usage for a school: questions=1, input_tokens=..., ai_errors=1..."""
    from app.models.school import SamUsage
    amounts = {k: int(v or 0) for k, v in amounts.items() if v}
    if not amounts or not school_id:
        return
    db = SessionLocal()
    try:
        today = datetime.now(timezone.utc).date()
        row = db.query(SamUsage).filter(SamUsage.school_id == school_id, SamUsage.day == today).first()
        if row is None:
            row = SamUsage(school_id=school_id, day=today, **{c: 0 for c in _COLUMNS})
            db.add(row)
            try:
                db.flush()
            except IntegrityError:  # another request made today's row first
                db.rollback()
                row = db.query(SamUsage).filter(SamUsage.school_id == school_id, SamUsage.day == today).one()
        for k, v in amounts.items():
            if k in _COLUMNS:
                setattr(row, k, (getattr(row, k) or 0) + v)
        db.commit()
        db.query(SamUsage).filter(SamUsage.day < today - timedelta(days=USAGE_DAYS)).delete(synchronize_session=False)
        db.commit()
    except Exception:  # noqa: BLE001 - counting must never break Sam
        log.exception("could not count Sam usage for school %s", school_id)
        db.rollback()
    finally:
        db.close()


_COLUMNS = ("questions", "input_tokens", "output_tokens", "lookups", "proposals", "applied",
            "ai_errors", "tool_errors", "action_errors")


def usage(db: Session, days: int = 30, school_id: int | None = None) -> dict:
    from app.models.school import SamUsage
    since = date.today() - timedelta(days=max(1, min(days, USAGE_DAYS)))
    q = db.query(SamUsage).filter(SamUsage.day >= since)
    if school_id is not None:
        q = q.filter(SamUsage.school_id == school_id)
    rows = q.all()
    totals = {c: sum(getattr(r, c) or 0 for r in rows) for c in _COLUMNS}
    by_day: dict = {}
    by_school: dict = {}
    for r in rows:
        d = by_day.setdefault(r.day.isoformat(), {c: 0 for c in _COLUMNS})
        s = by_school.setdefault(r.school_id, {c: 0 for c in _COLUMNS})
        for c in _COLUMNS:
            d[c] += getattr(r, c) or 0
            s[c] += getattr(r, c) or 0
    return {"days": days, "totals": totals, "by_day": dict(sorted(by_day.items())), "by_school": by_school}


def history(db: Session, school_id: int, user_id: int, is_admin: bool, limit: int = 30) -> list[dict]:
    """The school's changes made through Sam, newest first, for the panel's
    "Changes made" view. Each says whether it was undone, and - for the
    admin who made it, within the hour - carries its undo token."""
    import jwt as _jwt

    from app.core.config import settings
    from app.models.school import SamAction
    from app.models.user import User
    rows = db.query(SamAction).filter(SamAction.school_id == school_id).order_by(SamAction.id.desc()).limit(limit).all()
    used = {r.token_id for r in db.query(SamAction.token_id).filter(SamAction.school_id == school_id,
                                                                     SamAction.op == "undo")}
    names = {u.id: (u.name or u.email) for u in db.query(User).filter(User.id.in_({r.user_id for r in rows} or {0}))}
    out = []
    for r in rows:
        undo_token = (r.result or {}).get("undo_token")
        undone, can_undo = False, False
        if undo_token:
            try:
                claims = _jwt.decode(undo_token, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                                     audience="sam-action", options={"verify_exp": False})
                undone = claims.get("jti") in used
                fresh = claims.get("exp", 0) > datetime.now(timezone.utc).timestamp()
                can_undo = is_admin and r.user_id == user_id and fresh and not undone and r.status == "applied"
            except _jwt.PyJWTError:
                pass
        out.append({
            "id": r.id, "op": r.op, "status": r.status, "title": r.title, "summary": r.summary,
            "message": (r.result or {}).get("message"), "by": names.get(r.user_id, "someone"),
            "created_at": r.created_at, "undone": undone,
            "undo_token": undo_token if can_undo else None,
        })
    return out
