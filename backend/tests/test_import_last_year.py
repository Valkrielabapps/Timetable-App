"""
Last year's timetable as the starting point: each section's printed week
(class teacher and class on top, period numbers, then "SUBJECT-TEACHER" in
every cell) read into the sections, subjects, teachers, class teachers,
periods of each subject and who taught them - and the shape of the week.
Modelled on a real school's file.
"""
from app.core.database import SessionLocal
from app.models.school import ClassGroup, Period, Subject, SubjectRequirement, Teacher
from app.services.smart_import import _split_cell, plan_tables, read_sheets, smart_rows
from tests.conftest import create_school, signup
from tests.test_smart_import import NoAI, xlsx

DAYS = ["Mon", "Tues", "Wed", "Thurs", "Frid"]


def week(header, rows, number_row=True):
    out = [header]
    if number_row:
        out.append(["Days", 1, 2, 3, 4, 5])
    for d, r in zip(DAYS, rows):
        out.append([d] + r)
    return out


SENIOR = week(["Tr's Name :  MRS.ROSEE-   XI A"], [
    ["BIO-ROS,BHAG", "BHAGYA", "MAT-DEVA", "ENG-V'G", "GAME-KALKATH,JOSEPH"],
    ["BIO-ROS,BHAG", "BHAGYA", "MAT-DEVA", "ENG-V'G", "PHY-KARTHIGAI"],
    ["MAT-DEVA", "PHY-KARTHIGAI", "BIP-ROSEE", "ENG-V'G", "CHEM-VAHINI"],
    ["MAT-DEVA", "PHY-KARTHI", "CHEM-VAHINI", "MAT-DEV", "CHEM-VAHINI"],
    ["PHY-KARTHIGAI", "CHEM-VAHINI", "MAT-DEVA", "ENG-V'G", "ELECTIVES"],
]) + week(["Teacher's Name  :      11 C", None, "MRS.VIJAYA GEETHA", None, None, "X  A"], [
    ["ENG-V'G", "MAT-JEROM", "ENG-2-SOFIA", "GAME-KAL,JO", "SOC-VINO"],
    ["ENG-V'G", "MAT-JEROM", "EN-2-SOFIA", "SOC-VINOTHINI", "MAT-JEROM"],
    ["ENG-V'G", "MAT-JEROM", "SOC-VINO", "SOC-VINOTHINI", "MAT-JEROM"],
    ["2LN-LAVANYA", "MAT-JEROM", "ENG-2-SOFIA", "SOC-VINO", "ELECTIVES"],
    ["2LN-LAVANYA", "MAT-JEROM", "MAT-LEKAREAD-JENITA", "SOC-VINO", "ENG-V'G"],
])
PRIMARY = week(["TEACHERS NAME-MS.PERSIS                    I A"], [
    ["ENG-PERSIS", "MAT-SWATHY", "EVS-KRITHIKA", "C.T-PERSIS", "H.W-PERSIS"],
    ["ENG-PERSIS", "MAT-SWATHI", "EVS-KRITHI", "C.T-PERSIS", "H.W-PER"],
    ["ENG-PERSIS", "MAT-SWATHY", "EVS-KRITHI", "C.T-PERSIS", "H.W-PER"],
    ["READ-PER", "MAT-SWATHY", "EVS-KRITHIKA", "C.T-PERSIS", "H.W-PER"],
    ["ENG-PERSIS", "MAT-SWATHY", "EVS-KRITHIKA", "C.T-PERSIS", "H.W-PERSIS"],
]) + week(["TEACHERS NAME :   BLESSY                   II B"], [
    ["ENG-BLESSY", "MAT-SWATHY", "HIN-PARAM", "C.T-BLESSY", "H.W-BLESSY"],
    ["ENG-BLESSY", "MAT-SWATHY", "HIN-PARAMESHWARI", "C.T-BLESSY", "H.W-BLESSY"],
    ["ENG-BLESSY", "MAT-SWATHY", "HIN-PARAM", "C.T-BLESSY", "H.W-BLESSY"],
    ["ENG-BLESSY", "MAT-SWATHY", "EVS-KRITHI", "C.T-BLESSY", "H.W-BLESSY"],
    ["ENG-BLESSY", "MAT-SWATHY", "EVS-KRITHIKA", "C.T-BLESSY", "H.W-BLESSY"],
])
FILE = xlsx(("XI AND XII", SENIOR), ("I TO V", PRIMARY))


def test_reading_a_cell():
    assert _split_cell("BIO-ROS,BHAG") == ("BIO", ["ROS", "BHAG"])
    assert _split_cell("BIO-ROS/VIGN") == ("BIO", ["ROS", "VIGN"])
    assert _split_cell("ENG-2-SOFIA") == ("ENG 2", ["SOFIA"])
    assert _split_cell("BHAGYA") == ("", ["BHAGYA"])
    assert _split_cell("MAT-LEKAREAD-JENITA")[0] == "?"
    # A short code with the teacher in brackets.
    assert _split_cell("M (MEENA)") == ("M", ["MEENA"]) and _split_cell("SC (ARUN)") == ("SC", ["ARUN"])
    assert _split_cell("Hindi (3rd language)")[0] != "Hindi"  # not a person in the brackets


def test_every_section_its_periods_teachers_and_class_teacher():
    _, tables = plan_tables(read_sheets("t.xlsx", FILE))
    by = {t["label"]: t for t in tables}
    assert set(by) == {"Class XI A", "Class X A", "Class I A", "Class II B"}
    xi = {s: (n, w.strip()) for s, n, w in by["Class XI A"]["items"]}
    assert by["Class XI A"]["class_teacher"] == "Rosee"
    assert xi["BIO"][0] == "5" and set(xi["BIO"][1].split()) == {"Rosee", "Bhagya"}  # "BHAGYA" alone continues the lab; "BIP" is BIO
    assert xi["MAT"] == ("6", "Deva")  # "DEV" is Deva
    assert xi["PHY"] == ("4", "Karthigai")  # "KARTHI" too
    assert xi["ENG"] == ("4", "Vijaya Geetha")  # "V'G": her initials
    assert xi["ELECTIVES"] == ("1", "")  # a subject alone, not a teacher
    xa = {s: (n, w.strip()) for s, n, w in by["Class X A"]["items"]}
    assert by["Class X A"]["class_teacher"] == "Vijaya Geetha"
    assert xa["ENG 2"] == ("3", "Sofia")  # "EN-2" is "ENG-2"
    assert xa["SOC"] == ("6", "Vinothini")
    assert xa["GAME"][1].split("\n") == ["Kalkath", "Joseph"]  # "KAL,JO" from the same subject elsewhere
    assert sum(int(n) for n, _ in xa.values()) == 24  # the unreadable cell is left out
    ia = {s: (n, w.strip()) for s, n, w in by["Class I A"]["items"]}
    assert ia["MAT"] == ("5", "Swathy") and ia["EVS"] == ("5", "Krithika") and ia["H.W"] == ("5", "Persis")
    assert by["Class II B"]["class_teacher"] == "Blessy"
    assert {s: w.strip() for s, _, w in by["Class II B"]["items"]}["HIN"] == "Parameshwari"
    week = by["Class I A"]["week"]
    assert (week["days"], week["periods"]) == ([0, 1, 2, 3, 4], 5)


def test_the_teachers_import_reads_it_too():
    rows, _ = smart_rows("teachers", "t.xlsx", FILE, ai=NoAI())
    by = {r["name"]: r["qualified_subjects"].split(";") for r in rows}
    assert "Maths" in by["Swathy"] and "Swathi" not in by
    assert "Biology" in by["Bhagya"]


def test_starting_from_it_sets_up_the_school(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid},
                    files={"file": ("last year.xlsx", FILE, "application/octet-stream")}, headers=h)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["from_timetable"] and (p["week"]["days"], p["week"]["periods"]) == ([0, 1, 2, 3, 4], 5)
    # Nobody it could be confused with: only what to do with the timetable
    # itself is asked - the language and elective periods as blocks, the class
    # teacher's and homework periods at the same time every day, and keeping
    # last year's as it was.
    assert "Deva" in p["new_teachers"]
    # This cut-down file has Swathy and Krithika in I A and II B at the same
    # time, so it asks whether each is two people; here each is one.
    # And what its own short codes "ENG 2" and "H.W" mean, and what the two
    # "ELECTIVES" blocks (XI A, X A) are, which the timetable doesn't say.
    ids = {q["id"] for q in p["questions"]}
    assert ids - {i for i in ids if i.startswith("what:")} == {
        "blocks:all", "fixed:all", "asis", "same:Swathy", "same:Krithika", "code:ENG 2", "code:H.W"}
    assert len([i for i in ids if i.startswith("what:")]) == 2
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    answers.update({"same:Swathy": "one", "same:Krithika": "one"})
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["periods"] == 25
    assert r.json()["kept_as_version"]["not_placed"] == 0
    db = SessionLocal()
    try:
        assert db.query(Period).filter_by(school_id=sid).count() == 25
        subs = {s.id: s.name for s in db.query(Subject).filter_by(school_id=sid)}
        names = {t.id: t.name for t in db.query(Teacher).filter_by(school_id=sid)}
        g = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 11", name="A").one()
        assert names[g.class_teacher_id] == "Rosee"
        plan = {subs[x.subject_id]: (x.periods_per_week, names.get(x.preferred_teacher_id))
                for x in db.query(SubjectRequirement).filter_by(class_group_id=g.id)}
        assert plan["Maths"] == (6, "Deva") and plan["English"] == (4, "Vijaya Geetha")
        ia = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 1", name="A").one()
        assert names[ia.class_teacher_id] == "Persis"
        # Everyone is qualified for what they taught.
        deva = db.query(Teacher).filter_by(school_id=sid, name="Deva").one()
        assert "Maths" in {subs[i] for i in deva.qualified_subject_ids}
    finally:
        db.close()


STAFF = [["S.NO", "HIGH SCHOOL ENGLISH"], ["1", "Mrs. Vijaya Geetha"], ["2", "Mrs. Sofia"], ["3", "Ms. Mary Josefa"],
         ["", "MATHS"], ["4", "Mr.Devasenapathy"], ["5", "Mr.Jerom"], ["6", "Ms.Swathi"],
         ["", "SOCIAL"], ["7", "Mrs.Vinothini"], ["", "PRIMARY SCIENCE"], ["8", "Mrs.Krithika"],
         ["", "ACCOUNTANCY"], ["9", "Mrs. Subha sri"], ["", "SUPW"], ["10", "Ms. Subhashini"], ["11", "Mr.Naveen"]]
SUPW = week(["TEACHERS NAME :  MRS.SUBHA SRI      XII C"], [
    ["ACCO-SUBHA", "SUPW-SUBHA", "ACCO-SUBHA", "MAT-DEVA", "SOC-VINO"],
    ["ACCO-SUBHA", "SUPW-SUBHA", "ACCO-SUBHA", "MAT-DEVA", "SOC-VINO"],
    ["ACCO-SUBHA", "SUPW-SUBHA", "ACCO-SUBHA", "MAT-DEVA", "SOC-VINO"],
    ["ACCO-SUBHA", "SUPW-SUBHA", "ACCO-SUBHA", "MAT-DEVA", "SOC-VINO"],
    ["ACCO-SUBHA", "SUPW-SUBHA", "ACCO-SUBHA", "MAT-DEVA", "SOC-VINO"],
])


def test_a_staff_list_is_read_as_teachers_with_their_department():
    rows, info = smart_rows("teachers", "staff.xlsx", xlsx(("staff", STAFF)), ai=NoAI())
    by = {r["name"]: r["qualified_subjects"] for r in rows}
    assert by["Mary Josefa"] == "English" and by["Devasenapathy"] == "Maths" and by["Subhashini"] == "SUPW"
    assert by["Subha Sri"] == "Accountancy" and "Naveen" in by
    assert "MATHS" not in by and "S.NO" not in by


def test_with_the_staff_list_short_names_become_full_ones(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    timetable = xlsx(("XI AND XII", SENIOR + SUPW), ("I TO V", PRIMARY))
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h, files={
        "file": ("last year.xlsx", timetable, "application/octet-stream"),
        "staff_file": ("staff.xlsx", xlsx(("staff", STAFF)), "application/octet-stream")})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["staff_listed"] == 11
    by = {t["label"]: {it["raw"]: it["teachers"] for it in t["items"]} for t in p["plan"]["tables"]}
    assert by["Class XII C"]["SUPW"] == ["Subhashini"]  # SUPW-SUBHA: the SUPW teacher
    assert by["Class XII C"]["ACCO"] == ["Subha Sri"]  # ACCO-SUBHA: the accountancy teacher
    assert by["Class XI A"]["MAT"] == ["Devasenapathy"] and by["Class X A"]["SOC"] == ["Vinothini"]
    assert by["Class I A"]["MAT"] == ["Swathi"]  # the staff list's own spelling
    assert by["Class X A"]["MAT"] == ["Jerom"]
    assert "Naveen" in p["new_teachers"]  # on the list, not in the timetable: still added
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        subs = {s.id: s.name for s in db.query(Subject).filter_by(school_id=sid)}
        naveen = db.query(Teacher).filter_by(school_id=sid, name="Naveen").one()
        assert [subs[i] for i in naveen.qualified_subject_ids] == ["SUPW"]
        assert db.query(Teacher).filter_by(school_id=sid, name="Subha").count() == 0
    finally:
        db.close()
