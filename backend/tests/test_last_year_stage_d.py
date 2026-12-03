"""
Last year's timetable, stage D: the shape of the week.

- a Saturday half day stays a half day when the week is made;
- grades that went home early (Grade 1 after period 4) are asked about and,
  if kept, saved as shorter days;
- primary and senior bells that differ are said, the week taking the times
  most classes have;
- a school whose week is set up already and differs from last year's is told
  before saving, with how many of last year's lessons won't fit.
"""
from app.core.database import SessionLocal
from app.models.school import Period, School
from tests.conftest import create_school, signup
from tests.test_smart_import import xlsx

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
SENIOR_DAY = ["ENG-ALICE", "MAT-ANITA", "SCI-SIVA", "SOC-MARY", "HIN-MALAR", "TAM-KAVERI"]
SENIOR_SAT = ["ENG-ALICE", "MAT-ANITA", "SCI-SIVA"]
PRIMARY_DAY = ["ENG-ROSE", "MAT-JOY", "EVS-LILY", "TAM-RANI"]
PRIMARY_SAT = ["ENG-ROSE", "MAT-JOY"]
SENIOR_BELLS = ["Time", "8:00-8:40", "8:40-9:20", "9:20-10:00", "10:20-11:00", "11:00-11:40", "11:40-12:20"]
PRIMARY_BELLS = ["Time", "8:30-9:10", "9:10-9:50", "9:50-10:30", "10:50-11:30", "11:30-12:10", "12:10-12:50"]


def grid(label, day, sat, bells=None):
    rows = [[f"CLASS TEACHER: MRS.SUBHA   {label}"], ["Days", 1, 2, 3, 4, 5, 6]]
    if bells:
        rows.append(bells)
    for d in DAYS:
        rows.append([d] + (sat if d == "Sat" else day))
    return rows + [[]]


def file_(bells=False):
    sb, pb = (SENIOR_BELLS, PRIMARY_BELLS) if bells else (None, None)
    rows = (grid("VII A", SENIOR_DAY, SENIOR_SAT, sb) + grid("VII B", SENIOR_DAY, SENIOR_SAT, sb)
            + grid("VIII A", SENIOR_DAY, SENIOR_SAT, sb)
            + grid("I A", PRIMARY_DAY, PRIMARY_SAT, pb) + grid("I B", PRIMARY_DAY, PRIMARY_SAT, pb))
    return xlsx(("T", rows))


def preview(client, content, h=None, sid=None):
    if h is None:
        _, h = signup(client)
        sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", content, "application/octet-stream")})
    assert r.status_code == 200, r.text
    return sid, h, r.json()


def save(client, sid, h, p, **answers):
    a = {q["id"]: q["suggested"] for q in p["questions"]}
    a.update(answers)
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": a}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_saturday_half_day_and_an_early_grade(client):
    sid, h, p = preview(client, file_())
    assert p["week"]["periods"] == 6 and p["week"]["day_periods"] == {"5": 3}
    q = next(q for q in p["questions"] if q["id"] == "shorter:all")
    assert "Grade 1 after period 4 (Saturday: period 2)" in q["text"]
    res = save(client, sid, h, p)
    assert res["periods"] == 5 * 6 + 3 and res["shorter"] == 1
    db = SessionLocal()
    try:
        sat = [x for x in db.query(Period).filter_by(school_id=sid, day_of_week=5) if not x.is_break]
        assert len(sat) == 3
        limits = db.get(School, sid).grade_day_limits
        assert limits == [{"grades": ["Grade 1"], "periods_per_day": 4, "by_day": {"5": 2}}]
    finally:
        db.close()


def test_an_early_grade_can_be_kept_as_long_as_everyone(client):
    sid, h, p = preview(client, file_())
    save(client, sid, h, p, **{"shorter:all": "no"})
    db = SessionLocal()
    try:
        assert not db.get(School, sid).grade_day_limits
    finally:
        db.close()


def test_a_free_last_period_in_one_section_is_not_a_shorter_day(client):
    # VII B is free in period 6 on Monday; VII A isn't: not a shorter day.
    day_b = SENIOR_DAY[:5] + [None]
    rows = grid("VII A", SENIOR_DAY, SENIOR_DAY) + grid("VII B", day_b, SENIOR_DAY)
    _, _, p = preview(client, xlsx(("T", rows)))
    assert not p["week"].get("day_periods")
    assert not any(q["id"] == "shorter:all" for q in p["questions"])


def test_different_bells_are_said(client):
    _, _, p = preview(client, file_(bells=True))
    assert any("Bell times differ" in c and "period 1 at 8:00" in c and "Class I A" in c and "8:30" in c
               for c in p["checks"])
    # The week takes the times most classes have: the senior school's.
    assert any("8:00-8:40" in f for f in p["found"])


def test_a_week_already_set_up_that_differs_is_said_before_saving(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    for d in range(5):
        for o in range(5):
            r = client.post("/api/periods", json={"school_id": sid, "day_of_week": d, "order": o,
                                                  "label": f"P{o + 1}"}, headers=h)
            assert r.status_code in (200, 201), r.text
    _, _, p = preview(client, file_(), h=h, sid=sid)
    line = next(c for c in p["checks"] if c.startswith("Your week in Setup"))
    assert "Mon–Fri, 5 periods a day" in line and "Mon–Sat, 6 periods a day (Saturday 3)" in line
    # Period 6 on weekdays and every Saturday lesson: 3 senior sections x (5 + 3) + 2 primary x 2.
    assert "28 of last year's lessons fall outside your week" in line
