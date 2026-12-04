"""
Importing a subject list never wipes a room type a subject already has.
Taken from the subject-import evaluation: re-importing a plain list of
names cleared Science's lab, Computer Science's computer room and more in
11 of 12 files, and a duplicate row's room type was dropped or picked at
random.
"""
from app.models.school import School, Subject
from app.services.bulk_import import import_subjects
from app.services.smart_import import smart_rows
from tests.conftest import create_school, signup
from tests.test_smart_import import NoAI


def _school(db, rooms):
    s = School(name="Rooms School")
    db.add(s)
    db.flush()
    for name, room in rooms.items():
        db.add(Subject(school_id=s.id, name=name, required_room_type=room))
    db.commit()
    return s.id


def _rooms(db, sid):
    return {x.name: x.required_room_type for x in db.query(Subject).filter(Subject.school_id == sid)}


def test_a_blank_room_type_keeps_the_saved_one(orm_db):
    sid = _school(orm_db, {"Chemistry": "Chemistry Lab", "Computer Science": "Computer Lab", "English": None})
    result = import_subjects(orm_db, sid, [{"name": "Chemistry"}, {"name": "computer science", "required_room_type": ""},
                                           {"name": "English", "required_room_type": "Classroom"}])
    assert (result.created, result.updated) == (0, 3)
    assert _rooms(orm_db, sid) == {"Chemistry": "Chemistry Lab", "Computer Science": "Computer Lab",
                                   "English": "Classroom"}


def test_a_given_room_type_still_replaces_the_old_one(orm_db):
    sid = _school(orm_db, {"Physics": "Lab"})
    import_subjects(orm_db, sid, [{"name": "Physics", "required_room_type": "Physics Lab"}])
    assert _rooms(orm_db, sid) == {"Physics": "Physics Lab"}


def test_duplicate_rows_keep_a_room_type_given_on_any_of_them():
    sheet = b"Subject,Room Type\nPhysics,\nPHYSICS,Physics Lab\nEnglish,\n"
    rows, info = smart_rows("subjects", "d.csv", sheet, ai=NoAI())
    assert rows == [{"name": "Physics", "required_room_type": "Physics Lab"}, {"name": "English"}]
    assert info["room_conflicts"] == {}


def test_two_different_room_types_for_one_subject_are_flagged(client):
    _, h = signup(client, email="rooms-admin@example.com")
    sid = create_school(client, h, name="Room Check School")["id"]
    client.post("/api/subjects", json={"school_id": sid, "name": "Science", "required_room_type": "Science Lab"},
                headers=h)
    sheet = b"Subject,Room Type\nBiology,Biology Lab\nBIOLOGY,Science Lab\nScience,\n"
    p = client.post("/api/subjects/bulk-import/preview", data={"school_id": sid},
                    files={"file": ("d.csv", sheet, "text/csv")}, headers=h).json()
    assert p["rows"] == [{"name": "Biology", "required_room_type": "Biology Lab"}, {"name": "Science"}]
    assert p["row_notes"][0] == ["Given two room types: Biology Lab, Science Lab"]
    assert any("“Biology” is in the sheet more than once with different room types (Biology Lab, Science Lab)" in c
               for c in p["checks"])
    # Saving what was shown keeps Science's lab, which the sheet left blank.
    c = client.post("/api/subjects/bulk-import/commit", json={"school_id": sid, "rows": p["rows"]}, headers=h).json()
    assert (c["created"], c["updated"]) == (1, 1)
    subjects = {s["name"]: s["required_room_type"] for s in
                client.get(f"/api/subjects?school_id={sid}", headers=h).json()}
    assert subjects == {"Science": "Science Lab", "Biology": "Biology Lab"}
