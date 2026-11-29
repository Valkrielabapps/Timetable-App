"""
Sam's third batch: things that reach other people, and files.

Sending the day's cover by email and inviting a colleague both send email
that can't be taken back, so their cards are marked `double_check`: Confirm
asks once more ("This sends emails...") before anything goes. They run
through the same handlers as the Substitutions screen's "Send to teachers"
and Settings > Team's invite, with the same quotas and plan limits.

A file dropped into the chat is not read here. Sam works out what it is
(staff list, subject list, rooms, class plans, last year's timetable) and
calls `open_file_import`; the chat then offers to open the app's own upload
for that kind with the file, so the preview, the questions and the Import
button are exactly the ones on the upload screens.
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException
from sqlalchemy import func

from app.models.school import SchoolInvite, SchoolMembership, SubstitutionLog, Teacher
from app.models.user import User
from app.services import sam_actions as base
from app.services.sam_actions import ActionError, _admin_only, _done, _proposal

IMPORT_KINDS = {
    "teachers": "staff list",
    "subjects": "subject list",
    "rooms": "room list",
    "class_plans": "class plans (allotment sheet)",
    "last_year": "last year's timetable",
}


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


# --- emailing the day's cover --------------------------------------------------------

def propose_send_cover(db, school, user, role, args):
    _admin_only(role)
    from app.services.sam_actions_more import _cover_date
    from app.services.substitution_notify import log_date
    day = _cover_date(args.get("date"))
    logs = [lg for lg in db.query(SubstitutionLog).filter(SubstitutionLog.school_id == school.id) if log_date(lg) == day]
    if not logs:
        raise ActionError(f"There's no cover saved for {day.strftime('%A %d %b')} yet. Arrange it first.")
    covering = set()
    for lg in logs:
        for c in lg.changes or []:
            if c.get("substituting_teacher_id"):
                covering.add(c["substituting_teacher_id"])
    teachers = {t.id: t for t in db.query(Teacher).filter(Teacher.school_id == school.id)}
    everyone = bool(args.get("everyone"))
    with_email = sorted(teachers[i].name for i in covering if i in teachers and teachers[i].email)
    without = sorted(teachers[i].name for i in covering if i in teachers and not teachers[i].email)
    if not with_email and not everyone:
        raise ActionError("None of the covering teachers has an email address. Add their emails under Teachers.")
    changes = [f"Email {', '.join(with_email)} their cover for {day.strftime('%A %d %b')}, with a calendar invite"]
    if everyone:
        n = sum(1 for t in teachers.values() if t.email)
        changes.append(f"Also send the whole day's arrangement to every teacher with an email ({n})")
    warnings = ["Emails can't be taken back once sent."]
    if without:
        warnings.append(f"No email address, so not sent: {', '.join(without)}")
    return _proposal("send_cover", school, user, {"date": day.isoformat(), "everyone": everyone},
                     f"Send cover for {day.strftime('%A %d %b')}", changes, warnings, undoable=False) | {"double_check": True}


def _exec_send_cover(db, school, user, data):
    from app.routers import substitutions as sub_r
    res = sub_r.notify_teachers(school.id, sub_r.NotifyIn(date=date.fromisoformat(data["date"]), category=None,
                                                          everyone=data["everyone"]), db, user)
    res = res if isinstance(res, dict) else {}
    sent, no_email, failed = res.get("sent") or [], res.get("no_email") or [], res.get("failed") or []
    details = []
    if no_email:
        details.append(f"No email address: {', '.join(no_email)}")
    if failed:
        details.append(f"Couldn't be sent: {', '.join(failed)}. Try again in a while.")
    return _done(f"Sent to {_plural(len(sent), 'teacher')}." if sent else "Nothing was sent.", details)


# --- inviting a colleague ----------------------------------------------------------------

def propose_invite(db, school, user, role, args):
    _admin_only(role)
    from pydantic import ValidationError

    from app.schemas.membership import InviteCreate
    from app.services import plans
    want = str(args.get("role") or "viewer").lower()
    want = "admin" if want.startswith("admin") else "viewer"
    try:
        inv = InviteCreate(email=str(args.get("email") or "").strip(), role=want)
    except ValidationError:
        raise ActionError("That doesn't look like an email address.") from None
    member = (db.query(SchoolMembership).join(User, User.id == SchoolMembership.user_id)
              .filter(SchoolMembership.school_id == school.id, func.lower(User.email) == inv.email).first())
    owner = db.get(User, school.owner_id) if school.owner_id else None
    if member or (owner and (owner.email or "").lower() == inv.email):
        raise ActionError(f"{inv.email} already has access to this school.")
    pending = db.query(SchoolInvite).filter(SchoolInvite.school_id == school.id, func.lower(SchoolInvite.email) == inv.email,
                                            SchoolInvite.status == "pending").first()
    if pending:
        raise ActionError(f"{inv.email} has already been invited and hasn't accepted yet.")
    try:
        plans.require_member_capacity(db, school)
    except HTTPException as e:
        raise ActionError(e.detail if isinstance(e.detail, str) else "Your plan can't add more people.") from None
    what = "can change everything" if want == "admin" else "can look but not change anything"
    return _proposal("invite", school, user, {"email": inv.email, "role": want},
                     f"Invite {inv.email}", [f"Email {inv.email} an invite to join {school.name} as {want} ({what})"],
                     ["The email can't be taken back, but the invite can be cancelled until they accept."]
                     ) | {"double_check": True}


def _exec_invite(db, school, user, data):
    from app.routers import schools as s_r
    from app.schemas.membership import InviteCreate
    inv = s_r.create_invite(school.id, InviteCreate(email=data["email"], role=data["role"]), db, user)
    sent = getattr(inv, "email_sent", False)
    msg = f"Invite sent to {data['email']}." if sent else \
        f"Invite made for {data['email']}, but the email didn't go out. Copy the link from Settings > Team."
    return _done(msg, [], base.undo_token(school, user, "revoke_invite", id=inv.id), {"tab": "settings"})


def _undo_invite(db, school, user, data):
    from app.routers import schools as s_r
    s_r.revoke_invite(school.id, data["id"], db, user)
    return _done("Invite cancelled. The link no longer works.")


# --- files in the chat -----------------------------------------------------------------

def open_file_import(kind: str) -> dict:
    if kind not in IMPORT_KINDS:
        return {"cannot": "Say which kind: " + ", ".join(IMPORT_KINDS)}
    return {"shown_to_user": f"A button to read the file as a {IMPORT_KINDS[kind]}", "nothing_changed_yet": True}


OPEN_IMPORT_TOOL = {
    "name": "open_file_import",
    "description": ("The user attached a file. Once you know what it is, call this to offer the matching upload: "
                    "teachers (a staff list), subjects (a subject list), rooms, class_plans (an allotment sheet: "
                    "which class gets how many periods of what, with teachers), last_year (last year's "
                    "timetable). It opens the app's own upload with their file, which shows what it read and "
                    "asks before saving. If you can't tell from the file name and their words, ask first."),
    "input_schema": {"type": "object", "properties": {"kind": {"type": "string", "enum": list(IMPORT_KINDS)}},
                     "required": ["kind"]},
}


# --- registration -------------------------------------------------------------------------

base.BUILDERS.update({"propose_send_cover": propose_send_cover, "propose_invite": propose_invite})
base.TOOL_SPECS.update({
    "propose_send_cover": ("Email the covering teachers their cover for a day (already saved), with calendar "
                           "invites. Asks the user twice; emails can't be unsent.", {
        "date": {"type": "string", "description": "'today', 'tomorrow', a weekday, or YYYY-MM-DD"},
        "everyone": {"type": "boolean", "description": "also send the whole day's arrangement to all teachers"}}, []),
    "propose_invite": ("Invite a colleague by email as admin (can change everything) or viewer (can only look). "
                       "Asks the user twice.", {
        "email": {"type": "string"}, "role": {"type": "string", "enum": ["admin", "viewer"]}}, ["email"]),
})
base.EXTRA_EXECUTE.update({"send_cover": _exec_send_cover, "invite": _exec_invite})
base.EXTRA_UNDO.update({"revoke_invite": _undo_invite})
