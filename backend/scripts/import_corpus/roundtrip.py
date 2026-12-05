"""
Round trip: a school's timetable exported by Rivelle, read back in.

Each corpus school (school-imports/generated/schools/*.json, every fact known)
is built in a scratch database with its timetable, exported with Rivelle's
own PDF and Excel export, and that file is imported into a new school through
"Start from last year's timetable" - the preview and the save the website
uses, answering every question with its suggested answer. What comes out is
compared with what went in:

  sections      every section, by grade and name
  lessons       every lesson at its day and period: subject and teacher
  plan          each section's periods of each subject, and who teaches it
  blocks        each block's sections, periods and groups (subject + teacher,
                and which sections' students are in each group)
  week          days, periods a day, breaks
  teachers      every teacher, by their full name

A file Rivelle wrote has everything in it, so anything below 100 is the
reader losing something.

    python scripts/import_corpus/roundtrip.py              # every school, PDF and Excel
    python scripts/import_corpus/roundtrip.py --detail     # what each one got wrong
    python scripts/import_corpus/roundtrip.py --only 03 --format pdf
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
_DB = Path(tempfile.mkdtemp()) / "roundtrip.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_DB}"

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import outreach, payment, problems, user  # noqa: E402,F401
from app.models.school import (  # noqa: E402
    ClassGroup, ElectiveBlock, ElectiveOption, Period, School, Subject, SubjectRequirement, Teacher, Timetable,
    TimetableEntry,
)
from app.models.user import User  # noqa: E402

CORPUS = HERE.parents[3] / "school-imports" / "generated" / "schools"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _split(sec: str) -> tuple[str, str]:
    return sec[:-1], sec[-1]


def build(db, truth: dict, partial_groups: bool = False) -> tuple[int, Timetable]:
    """The school in the database, with its timetable. partial_groups: in a
    block over three or more sections, the first groups take students from
    one section each plus the last section (7 A's Tamil group is 7 A and
    7 D), the way a language block often runs."""
    owner = User(email=f"rt{db.query(User).count()}@example.com", name="RT")
    db.add(owner)
    db.flush()
    school = School(name=truth["school"], owner_id=owner.id)
    db.add(school)
    db.flush()
    sid = school.id
    days = [DAYS.index(d) for d in truth["days"]]
    breaks = {b["after_period"]: b["name"] for b in truth.get("breaks") or []}
    bells = truth.get("bell_times") or []
    slot = {}
    for d in days:
        order = 0
        for n in range(1, truth["periods_per_day"] + 1):
            label = f"Period {n}" + (f" ({bells[n - 1]})" if n - 1 < len(bells) else "")
            p = Period(school_id=sid, day_of_week=d, order=order, label=label, kind="lesson")
            db.add(p)
            db.flush()
            slot[(d, n)] = p.id
            order += 1
            if n in breaks and n < truth["periods_per_day"]:
                db.add(Period(school_id=sid, day_of_week=d, order=order, label=breaks[n], kind="break"))
                order += 1
    subjects = {}
    for name in truth["subjects"]:
        s = Subject(school_id=sid, name=name)
        db.add(s)
        subjects[name] = s
    teachers = {}
    for t in truth["teachers"]:
        x = Teacher(school_id=sid, name=t["name"], qualified_subject_ids=[], qualified_grades=[])
        db.add(x)
        teachers[t["name"]] = x
    db.flush()
    groups = {}
    for sec in truth["sections"]:
        g, n = _split(sec)
        cg = ClassGroup(school_id=sid, grade=f"Grade {g}", name=n)
        db.add(cg)
        groups[sec] = cg
    db.flush()
    for t in truth["teachers"]:
        if t.get("class_teacher_of") in groups:
            groups[t["class_teacher_of"]].class_teacher_id = teachers[t["name"]].id
    for p in truth["plan"]:
        if p.get("block"):
            continue
        db.add(SubjectRequirement(class_group_id=groups[p["section"]].id, subject_id=subjects[p["subject"]].id,
                                  periods_per_week=p["periods"],
                                  preferred_teacher_id=teachers[p["teacher"]].id if p.get("teacher") else None))
    blocks = {}
    for b in truth["blocks"]:
        secs = [groups[s] for s in b["sections"]]
        options = []
        for i, gr in enumerate(b["groups"]):
            members = None
            if partial_groups and len(secs) >= 3 and i < len(secs) - 1 and gr["subject"] == b["groups"][0]["subject"]:
                members = [secs[i].id, secs[-1].id]
            options.append(ElectiveOption(subject_id=subjects[gr["subject"]].id,
                                          preferred_teacher_id=teachers[gr["teacher"]].id if gr.get("teacher") else None,
                                          label=gr.get("label"), class_group_ids=members))
        block = ElectiveBlock(school_id=sid, class_group_id=secs[0].id, name=b["name"],
                              periods_per_week=b["periods"], options=options)
        block.linked_sections = secs[1:]
        db.add(block)
        db.flush()
        blocks[b["name"]] = block
    tt = Timetable(school_id=sid, status="draft", solver_status="optimal", version_number=1, name="Truth")
    db.add(tt)
    db.flush()
    seen = set()
    for l in truth["lessons"]:
        if l.get("block"):
            block = blocks[l["block"]]
            opt = next(o for o in block.options if o.label == l.get("group") or (
                o.subject_id == subjects[l["subject"]].id and teachers.get(l["teacher"]) and
                o.preferred_teacher_id == teachers[l["teacher"]].id))
            cg = groups[l["section"]]
            if opt.class_group_ids and cg.id not in opt.class_group_ids:
                continue
            key = (cg.id, slot[(l["day"], l["period"])], opt.id)
            if key in seen:
                continue
            seen.add(key)
            db.add(TimetableEntry(timetable_id=tt.id, class_group_id=cg.id, subject_id=opt.subject_id,
                                  teacher_id=opt.preferred_teacher_id, period_id=slot[(l["day"], l["period"])],
                                  elective_block_id=block.id, elective_option_id=opt.id))
        else:
            db.add(TimetableEntry(timetable_id=tt.id, class_group_id=groups[l["section"]].id,
                                  subject_id=subjects[l["subject"]].id,
                                  teacher_id=teachers[l["teacher"]].id if l.get("teacher") else None,
                                  period_id=slot[(l["day"], l["period"])]))
    db.flush()
    school.current_timetable_id = tt.id
    db.commit()
    return sid, tt


def school_state(db, sid: int, tt_id: int | None = None) -> dict:
    """What a school has, in comparable terms."""
    from app.services.timetable_structure import lesson_numbers

    subs = {s.id: s.name for s in db.query(Subject).filter_by(school_id=sid)}
    names = {t.id: t.name for t in db.query(Teacher).filter_by(school_id=sid)}
    cgs = {c.id: c for c in db.query(ClassGroup).filter_by(school_id=sid)}
    label = {i: (c.grade.replace("Grade ", ""), c.name) for i, c in cgs.items()}
    periods = db.query(Period).filter_by(school_id=sid).all()
    numbers = lesson_numbers(periods)
    day = {p.id: p.day_of_week for p in periods}
    lessons = defaultdict(set)
    if tt_id is None:
        tt = (db.query(Timetable).filter_by(school_id=sid).order_by(Timetable.id.desc()).first())
        tt_id = tt.id if tt else None
    for e in db.query(TimetableEntry).filter_by(timetable_id=tt_id):
        lessons[(label[e.class_group_id], day[e.period_id], numbers.get(e.period_id))].add(
            (subs[e.subject_id], names.get(e.teacher_id, "")))
    plan = {}
    for r in db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(list(cgs))):
        who = names.get(r.preferred_teacher_id) or "/".join(sorted(names[i] for i in r.allowed_teacher_ids or []))
        plan[(label[r.class_group_id], subs[r.subject_id])] = (r.periods_per_week, who)
    blocks = []
    for b in db.query(ElectiveBlock).filter_by(school_id=sid):
        secs = [label[i] for i in b.section_ids]
        groups = sorted((subs[o.subject_id], names.get(o.preferred_teacher_id, ""),
                         tuple(sorted(label[i] for i in o.group_section_ids))) for o in b.options)
        blocks.append((tuple(sorted(secs)), b.periods_per_week, tuple(groups)))
    per_day = Counter(p.day_of_week for p in periods if p.id in numbers)
    breaks = sorted({(sum(1 for q in periods if q.day_of_week == p.day_of_week and q.order < p.order
                          and q.id in numbers), p.label) for p in periods if p.id not in numbers})
    return {"sections": set(label.values()), "lessons": lessons, "plan": plan, "blocks": sorted(blocks),
            "subjects": set(subs.values()),
            "week": (sorted(per_day.items()), breaks), "teachers": set(names.values()),
            "class_teachers": {label[i]: names.get(c.class_teacher_id) for i, c in cgs.items() if c.class_teacher_id}}


def compare(want: dict, got: dict) -> tuple[dict, list[str]]:
    notes = []

    def pct(right, total):
        return 100.0 if not total else round(100.0 * right / total, 1)

    scores = {}
    scores["sections"] = pct(len(want["sections"] & got["sections"]), len(want["sections"]))
    if want["sections"] - got["sections"]:
        notes.append(f"sections missing: {sorted(want['sections'] - got['sections'])}")
    keys = set(want["lessons"]) | set(got["lessons"])
    right = 0
    for k in sorted(keys, key=str):
        if want["lessons"].get(k) == got["lessons"].get(k):
            right += 1
        elif len(notes) < 40:
            notes.append(f"lesson {k}: want {sorted(want['lessons'].get(k, []))} got {sorted(got['lessons'].get(k, []))}")
    scores["lessons"] = pct(right, len(keys))
    # A subject one teacher took with two sections at once, read as a block
    # taught to them together, is the same plan.
    together = {(sec, sub, t, b[1]) for b in got["blocks"] for sub, t, secs in b[2] for sec in secs}
    for k, v in list(want["plan"].items()):
        if k not in got["plan"] and (k[0], k[1], v[1], v[0]) in together:
            got["plan"][k] = v
    pk = set(want["plan"]) | set(got["plan"])
    right = sum(1 for k in pk if want["plan"].get(k) == got["plan"].get(k))
    for k in sorted(pk, key=str):
        if want["plan"].get(k) != got["plan"].get(k) and len(notes) < 60:
            notes.append(f"plan {k}: want {want['plan'].get(k)} got {got['plan'].get(k)}")
    scores["plan"] = pct(right, len(pk))
    wb, gb = Counter(want["blocks"]), Counter(got["blocks"])
    scores["blocks"] = pct(sum((wb & gb).values()), max(sum(wb.values()), sum(gb.values())))
    for b in (wb - gb):
        notes.append(f"block not read as it was: {b}")
    for b in (gb - wb):
        notes.append(f"block read as: {b}")
    scores["week"] = 100.0 if want["week"] == got["week"] else 0.0
    if want["week"] != got["week"]:
        notes.append(f"week: want {want['week']} got {got['week']}")
    scores["teachers"] = pct(len(want["teachers"] & got["teachers"]), len(want["teachers"] | got["teachers"]))
    if want["teachers"] ^ got["teachers"]:
        notes.append(f"teachers missing {sorted(want['teachers'] - got['teachers'])[:8]}, "
                     f"extra {sorted(got['teachers'] - want['teachers'])[:8]}")
    extra = got["subjects"] - want["subjects"]
    scores["subjects"] = 100.0 if not extra else round(100.0 * len(got["subjects"] - extra) / len(got["subjects"]), 1)
    if extra:
        notes.append(f"subjects that weren't in the school: {sorted(extra)}")
    ct = set(want["class_teachers"].items())
    scores["class teachers"] = pct(len(ct & set(got["class_teachers"].items())), len(ct))
    return scores, notes


def run(path: Path, fmt: str, partial: bool) -> tuple[dict, list[str]]:
    from app.services import class_plan, export

    truth = json.loads(path.read_text())
    db = SessionLocal()
    try:
        sid, tt = build(db, truth, partial_groups=partial)
        content = export.build_pdf(db, tt) if fmt == "pdf" else export.build_excel(db, tt)
        want = school_state(db, sid, tt.id)
        owner = User(email=f"rt-in{db.query(User).count()}@example.com", name="RT")
        db.add(owner)
        db.flush()
        new = School(name=truth["school"], owner_id=owner.id)
        db.add(new)
        db.commit()
        pv = class_plan.build_preview(db, new.id, f"timetable.{ 'pdf' if fmt == 'pdf' else 'xlsx'}", content)
        answers = {}
        for q in pv["questions"]:
            a = q["suggested"]
            if q["id"].startswith("same:"):
                a = "one"
            if q["id"] == "splits:all":
                a = "share"
            if q["id"].startswith("what:"):
                a = "one"
            if q["id"] == "fixed:all":
                a = "no"
            if q["id"].startswith("code:"):
                a = "keep"
            answers[q["id"]] = a
        class_plan.commit(db, new.id, pv["plan"], answers)
        got = school_state(db, new.id)
        return compare(want, got)
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="only schools whose file name contains this")
    ap.add_argument("--format", choices=["pdf", "xlsx", "both"], default="both")
    ap.add_argument("--partial", action="store_true", help="also language blocks with groups from some sections")
    ap.add_argument("--detail", action="store_true")
    args = ap.parse_args()
    Base.metadata.create_all(engine)
    fmts = ["pdf", "xlsx"] if args.format == "both" else [args.format]
    totals: dict[str, list] = defaultdict(list)
    for path in sorted(CORPUS.glob("*.json")):
        if args.only and args.only not in path.name:
            continue
        for fmt in fmts:
            for partial in ([False, True] if args.partial else [False]):
                try:
                    scores, notes = run(path, fmt, partial)
                except Exception as exc:  # noqa: BLE001
                    scores, notes = {"crashed": 0.0}, [f"{type(exc).__name__}: {exc}"]
                tag = f"{path.stem} {fmt}{' partial' if partial else ''}"
                print(f"{tag:28} " + "  ".join(f"{k} {v:5.1f}" for k, v in scores.items()))
                for k, v in scores.items():
                    totals[k].append(v)
                if args.detail:
                    for n in notes[:25]:
                        print("    " + n)
    print("\nOVERALL " + "  ".join(f"{k} {sum(v) / len(v):5.1f}" for k, v in totals.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
