"""
What keeps Sam personal and continuous from one question to the next:

- notes: things the school told Sam that aren't saved anywhere else in the
  app (SamNote), kept across chats and devices, shown to Sam every turn;
- setup(): the school's configuration in a few words (type, week, grades,
  parts of the school, profile), so Sam never asks for what's saved;
- can_do(): what this user may and may not do, so instructions fit;
- refs(): the sections, teachers, subjects, rules and timetable versions a
  reply names, so the chat can offer to open each one;
- sources(): what Sam checked in the saved data this turn, so the chat can
  say "From your saved data: Teachers, Setup check" vs "From our chat".
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.models.school import ClassGroup, Constraint, ElectiveBlock, Period, SamNote, School, Subject, Teacher, Timetable

MAX_NOTES = 30
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# --- notes ------------------------------------------------------------------------

def notes(db: Session, school_id: int) -> list[SamNote]:
    return db.query(SamNote).filter(SamNote.school_id == school_id).order_by(SamNote.id).all()


def remember(db: Session, school_id: int, user_id: int | None, text: str) -> dict:
    text = " ".join(str(text or "").split())[:300]
    if len(text) < 3:
        return {"cannot": "Nothing to remember."}
    from app.services.sam_privacy import looks_personal
    if looks_personal(text):
        return {"cannot": "Notes can't hold personal details like phone numbers, email addresses or ID numbers."}
    have = notes(db, school_id)
    if any(n.text.lower() == text.lower() for n in have):
        return {"already_remembered": True}
    if len(have) >= MAX_NOTES:
        return {"cannot": f"Sam keeps up to {MAX_NOTES} notes. Ask them to forget one first."}
    n = SamNote(school_id=school_id, text=text, created_by_user_id=user_id)
    db.add(n)
    db.commit()
    return {"remembered": True, "id": n.id, "text": n.text}


def forget(db: Session, school_id: int, note_id) -> dict:
    try:
        n = db.get(SamNote, int(note_id))
    except (TypeError, ValueError):
        n = None
    if not n or n.school_id != school_id:
        return {"cannot": "There's no such note."}
    text = n.text
    db.delete(n)
    db.commit()
    return {"forgotten": True, "id": int(note_id), "text": text}


def notes_block(db: Session, school_id: int) -> str:
    rows = notes(db, school_id)
    if not rows:
        return ""
    return ("\n\n<school_notes>\n" + "\n".join(f"[{n.id}] {n.text}" for n in rows) + "\n</school_notes>\n"
            "These are things the school told you in earlier chats (saved as your notes). Use them; don't ask "
            "again. If one is out of date, say so and offer to forget it.")


NOTE_TOOLS = [
    {"name": "remember_note",
     "description": ("Save something the school told you that the app doesn't store anywhere else and that "
                     "will matter later - e.g. 'Saturday is a half day for Grades 1-5', 'Grade 11 has a Science "
                     "and a Commerce stream', 'Mrs Rao is the timetable coordinator'. Not for things the app "
                     "already saves (teachers, rules, plans - change those with the propose_ tools), not for "
                     "one-off requests, never anything about students or personal details (phone numbers, addresses, health, "
                     "family). Tell them you'll remember it."),
     "input_schema": {"type": "object", "properties": {"text": {"type": "string", "description": "one short sentence"}},
                      "required": ["text"]}},
    {"name": "forget_note",
     "description": "Forget one of your saved notes (by its [id]) when they say it's wrong or out of date.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
]


# --- configuration and permissions -------------------------------------------------

def setup(db: Session, school: School) -> str:
    sid = school.id
    bits = []
    if school.institution_type:
        bits.append(f"a {school.institution_type}")
    periods = db.query(Period).filter(Period.school_id == sid).all()
    lessons = [p for p in periods if (p.kind or "lesson") == "lesson"]
    if lessons:
        days = sorted({p.day_of_week for p in lessons})
        per_day = max(sum(1 for p in lessons if p.day_of_week == d) for d in days)
        breaks = sorted({(p.label or "Break") for p in periods if (p.kind or "lesson") == "break"})
        bits.append(f"week {', '.join(_DAYS[d] for d in days)}, up to {per_day} periods a day"
                    + (f", breaks: {', '.join(breaks[:4])}" if breaks else ""))
    grades = []
    for (g,) in db.query(ClassGroup.grade).filter(ClassGroup.school_id == sid).distinct():
        if g and g not in grades:
            grades.append(g)
    order = [g for g in (school.grade_order or []) if g in grades] + [g for g in grades if g not in (school.grade_order or [])]
    if order:
        bits.append("grades: " + ", ".join(order[:20]) + (" ..." if len(order) > 20 else ""))
    if school.grade_categories:
        bits.append("parts of the school set (e.g. primary / secondary)")
    if school.grade_day_limits:
        bits.append("some grades have shorter days")
    if school.fixed_periods:
        bits.append(f"{len(school.fixed_periods)} fixed periods")
    blocks = db.query(ElectiveBlock).filter(ElectiveBlock.school_id == sid).count()
    if blocks:
        bits.append(f"{blocks} elective blocks")
    labs = db.query(Subject).filter(Subject.school_id == sid, Subject.required_room_type.isnot(None)).count()
    if labs:
        bits.append(f"{labs} subjects need a special room")
    profile = school.profile or {}
    for key, label in (("board", "board"), ("city", "city")):
        if profile.get(key):
            bits.append(f"{label}: {str(profile[key])[:40]}")
    return "; ".join(bits)


def can_do(role: str) -> str:
    if role in ("owner", "admin"):
        return ("They're an admin: they can change everything in this school (and you can propose changes for "
                "them). Point them to the exact screen and button.")
    return ("They're a viewer: they can open every screen and export, but can't change anything, and you can't "
            "change things for them. Never tell them to click Add, Save, Generate or Delete; say an admin can "
            "do that, or what to ask their admin for.")


# --- what a reply refers to ----------------------------------------------------------

def _label(cg: ClassGroup) -> str:
    return f"{cg.grade} {cg.name}" if cg.grade else cg.name


def refs(db: Session, school_id: int, text: str, limit: int = 6) -> list[dict]:
    """Things a reply names, in the order it names them, as links the chat
    can open: {"type": section|teacher|subject|rule|version, "id", "label"}."""
    if not text:
        return []
    found: list[tuple[int, dict]] = []
    low = text.lower()

    def scan(name: str, ref: dict):
        if not name or len(name) < 2:
            return
        m = re.search(r"(?<![\w])" + re.escape(name.lower()) + r"(?![\w])", low)
        if m:
            found.append((m.start(), ref))

    for cg in db.query(ClassGroup).filter(ClassGroup.school_id == school_id):
        scan(_label(cg), {"type": "section", "id": cg.id, "label": _label(cg)})
    for t in db.query(Teacher).filter(Teacher.school_id == school_id):
        scan(t.name, {"type": "teacher", "id": t.id, "label": t.name})
    for s in db.query(Subject).filter(Subject.school_id == school_id):
        scan(s.name, {"type": "subject", "id": s.id, "label": s.name})
    for r in db.query(Constraint).filter(Constraint.school_id == school_id):
        d = (r.description or "").strip()
        if len(d) >= 12 and d.lower()[:60] in low:
            found.append((low.index(d.lower()[:60]), {"type": "rule", "id": r.id, "label": d[:50]}))
    for tt in db.query(Timetable).filter(Timetable.school_id == school_id):
        for name in filter(None, [tt.name, f"Version {tt.version_number}" if tt.version_number else None]):
            scan(name, {"type": "version", "id": tt.id, "label": name})
    found.sort(key=lambda x: x[0])
    out, seen = [], set()
    for _, ref in found:
        key = (ref["type"], ref["id"])
        if key in seen:
            continue
        seen.add(key)
        out.append(ref)
        if len(out) >= limit:
            break
    return out


# --- what Sam checked -------------------------------------------------------------------

SOURCE_LABELS = {
    "school_overview": "School overview",
    "setup_check": "Setup check",
    "find_teacher": "Teachers",
    "find_section": "Class plans",
    "list_rules": "Rules",
    "free_teachers": "Timetable",
    "whats_next": "Setup progress",
    "find_gaps": "Missing data check",
}


CHECKS = {"setup_check": "Setup check", "free_teachers": "Timetable", "timetable_check": "Timetable check"}


def sources(looked_at: list[str], used_notes: bool, has_history: bool, proposed: bool,
            timetable_checked: bool = False) -> dict:
    checked = [CHECKS[n] for n in dict.fromkeys(looked_at) if n in CHECKS]
    if timetable_checked and "Timetable check" not in checked:
        checked.append("Timetable check")
    saved = []
    for name in looked_at:
        label = SOURCE_LABELS.get(name)
        if label and label not in saved:
            saved.append(label)
    if proposed and "Your saved setup" not in saved:
        saved.append("Your saved setup")
    return {"saved": saved, "checked": checked, "notes": used_notes, "conversation": has_history}
