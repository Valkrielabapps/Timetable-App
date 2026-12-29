"""
Lesson plans: written or uploaded by a teacher, approved by an admin.

The properties under test:
  - a teacher (viewer) can hand in a plan for their own teacher record, found
    by their email or named, and sees only their own plans; an admin sees all;
  - only the author can edit it; any edit puts an approved or sent-back plan
    back in the admin's queue;
  - only an admin can approve or send back, and sending back needs a comment;
  - documents are checked (type, size, real contents, count) and come back
    only through the API, to the author and to admins;
  - one school's plans are invisible to another school;
  - without storage set up, uploads answer 503 and written plans still work.
"""
import io

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import Teacher
from tests.conftest import create_school, signup
from tests.test_access_control import _invite_and_accept

PDF = b"%PDF-1.4\n%fake but starts like a pdf\n"
DOCX = b"PK\x03\x04" + b"\x00" * 40


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "file_storage_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def world(client):
    """An admin, a school with two teachers, and a teacher account (viewer)
    whose email matches the first teacher."""
    _, admin = signup(client)
    school = create_school(client, admin)
    sid = school["id"]
    db = SessionLocal()
    try:
        asha = Teacher(school_id=sid, name="Asha Rao", email="asha@school-x.com")
        ravi = Teacher(school_id=sid, name="Ravi Khan", email="ravi@school-x.com")
        db.add_all([asha, ravi])
        db.commit()
        ids = (asha.id, ravi.id)
    finally:
        db.close()
    _, asha_h = _invite_and_accept(client, admin, sid, "asha@school-x.com", "viewer")
    _, ravi_h = _invite_and_accept(client, admin, sid, "ravi@school-x.com", "viewer")
    return {"sid": sid, "admin": admin, "asha": asha_h, "ravi": ravi_h, "asha_id": ids[0], "ravi_id": ids[1]}


def _base(w):
    return f"/api/schools/{w['sid']}/lesson-plans"


def _make(client, w, who="asha", **over):
    body = {"title": "Fractions, week 3", "date_from": "2026-12-14", "date_to": "2026-12-18", "content": "Mon: intro"}
    body.update(over)
    r = client.post(_base(w), json=body, headers=w[who])
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, w, plan_id, name="plan.pdf", data=PDF, who="asha"):
    return client.post(f"{_base(w)}/{plan_id}/files", files={"file": (name, io.BytesIO(data))}, headers=w[who])


def test_teacher_hands_in_a_plan_found_by_email(client, world):
    plan = _make(client, world)
    assert plan["teacher_id"] == world["asha_id"]
    assert plan["teacher_name"] == "Asha Rao"
    assert plan["status"] == "submitted"
    assert plan["is_mine"] is True


def test_a_plan_can_be_for_one_day_and_needs_sane_dates(client, world):
    plan = _make(client, world, date_to=None)
    assert plan["date_to"] == plan["date_from"]
    r = client.post(_base(world), json={"title": "x", "date_from": "2026-12-18", "date_to": "2026-12-14"}, headers=world["asha"])
    assert r.status_code == 422
    r = client.post(_base(world), json={"title": "x", "date_from": "2026-01-01", "date_to": "2026-12-14"}, headers=world["asha"])
    assert r.status_code == 422


def test_email_not_on_a_teacher_needs_a_choice(client, world):
    _, stranger = _invite_and_accept(client, world["admin"], world["sid"], "nobody@school-x.com", "viewer")
    body = {"title": "x", "date_from": "2026-12-14"}
    assert client.post(_base(world), json=body, headers=stranger).status_code == 422
    r = client.post(_base(world), json={**body, "teacher_id": world["ravi_id"]}, headers=stranger)
    assert r.status_code == 201
    assert r.json()["teacher_name"] == "Ravi Khan"


def test_teacher_sees_only_their_own_admin_sees_all(client, world):
    mine = _make(client, world, "asha")
    theirs = _make(client, world, "ravi", title="Algebra")
    asha_list = client.get(_base(world), headers=world["asha"]).json()
    assert [p["id"] for p in asha_list] == [mine["id"]]
    admin_list = client.get(_base(world), headers=world["admin"]).json()
    assert {p["id"] for p in admin_list} == {mine["id"], theirs["id"]}
    assert all(p["is_mine"] is False for p in admin_list)
    assert client.get(f"{_base(world)}/{theirs['id']}", headers=world["asha"]).status_code == 404
    assert client.get(f"{_base(world)}/{theirs['id']}", headers=world["admin"]).status_code == 200
    only = client.get(_base(world) + f"?teacher_id={world['ravi_id']}", headers=world["admin"]).json()
    assert [p["id"] for p in only] == [theirs["id"]]


def test_only_the_author_can_edit(client, world):
    plan = _make(client, world)
    url = f"{_base(world)}/{plan['id']}"
    assert client.patch(url, json={"title": "Hijack"}, headers=world["ravi"]).status_code in (403, 404)
    assert client.patch(url, json={"title": "Hijack"}, headers=world["admin"]).status_code == 403
    r = client.patch(url, json={"title": "Fractions, revised", "content": "Mon: recap"}, headers=world["asha"])
    assert r.status_code == 200
    assert r.json()["title"] == "Fractions, revised"
    assert r.json()["content"] == "Mon: recap"


def test_admin_approves_and_edit_sends_it_back_to_review(client, world):
    plan = _make(client, world)
    url = f"{_base(world)}/{plan['id']}"
    r = client.post(url + "/review", json={"decision": "approve", "comment": "Good"}, headers=world["admin"])
    assert r.status_code == 200
    assert r.json()["status"] == "approved"
    assert r.json()["reviewed_by_name"]
    assert r.json()["reviewer_comment"] == "Good"
    r = client.patch(url, json={"content": "Changed after approval"}, headers=world["asha"])
    assert r.json()["status"] == "submitted"
    assert r.json()["reviewer_comment"] is None
    assert r.json()["reviewed_at"] is None


def test_request_changes_needs_a_comment_and_teacher_sees_it(client, world):
    plan = _make(client, world)
    url = f"{_base(world)}/{plan['id']}/review"
    assert client.post(url, json={"decision": "request_changes"}, headers=world["admin"]).status_code == 422
    assert client.post(url, json={"decision": "request_changes", "comment": "  "}, headers=world["admin"]).status_code == 422
    r = client.post(url, json={"decision": "request_changes", "comment": "Add homework"}, headers=world["admin"])
    assert r.json()["status"] == "changes_requested"
    seen = client.get(f"{_base(world)}/{plan['id']}", headers=world["asha"]).json()
    assert seen["reviewer_comment"] == "Add homework"
    only_open = client.get(_base(world) + "?status=changes_requested", headers=world["asha"]).json()
    assert len(only_open) == 1
    assert client.get(_base(world) + "?status=bogus", headers=world["asha"]).status_code == 422


def test_a_teacher_cannot_review_their_own_plan(client, world):
    plan = _make(client, world)
    r = client.post(f"{_base(world)}/{plan['id']}/review", json={"decision": "approve"}, headers=world["asha"])
    assert r.status_code == 403


def test_delete_by_author_or_admin_not_others(client, world):
    a = _make(client, world, "asha")
    assert client.delete(f"{_base(world)}/{a['id']}", headers=world["ravi"]).status_code in (403, 404)
    assert client.delete(f"{_base(world)}/{a['id']}", headers=world["asha"]).status_code == 204
    b = _make(client, world, "asha")
    assert client.delete(f"{_base(world)}/{b['id']}", headers=world["admin"]).status_code == 204
    assert client.get(_base(world), headers=world["admin"]).json() == []


def test_upload_download_and_delete_a_document(client, world, storage):
    plan = _make(client, world)
    r = _upload(client, world, plan["id"])
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["filename"] == "plan.pdf"
    assert f["size_bytes"] == len(PDF)
    assert "storage_key" not in f
    got = client.get(f"{_base(world)}/{plan['id']}", headers=world["asha"]).json()
    assert [x["id"] for x in got["files"]] == [f["id"]]
    for who in ("asha", "admin"):
        d = client.get(f"{_base(world)}/{plan['id']}/files/{f['id']}", headers=world[who])
        assert d.status_code == 200
        assert d.content == PDF
        assert d.headers["content-type"] == "application/pdf"
        assert "attachment" in d.headers["content-disposition"]
    assert client.get(f"{_base(world)}/{plan['id']}/files/{f['id']}", headers=world["ravi"]).status_code == 404
    assert client.delete(f"{_base(world)}/{plan['id']}/files/{f['id']}", headers=world["ravi"]).status_code in (403, 404)
    assert client.delete(f"{_base(world)}/{plan['id']}/files/{f['id']}", headers=world["asha"]).status_code == 204
    assert client.get(f"{_base(world)}/{plan['id']}", headers=world["asha"]).json()["files"] == []
    assert not [p for p in storage.rglob("*") if p.is_file()]


def test_adding_a_document_puts_an_approved_plan_back_in_review(client, world, storage):
    plan = _make(client, world)
    client.post(f"{_base(world)}/{plan['id']}/review", json={"decision": "approve"}, headers=world["admin"])
    assert _upload(client, world, plan["id"], "a.docx", DOCX).status_code == 201
    assert client.get(f"{_base(world)}/{plan['id']}", headers=world["asha"]).json()["status"] == "submitted"


def test_only_the_author_can_attach(client, world, storage):
    plan = _make(client, world)
    assert _upload(client, world, plan["id"], who="admin").status_code == 403
    assert _upload(client, world, plan["id"], who="ravi").status_code in (403, 404)


@pytest.mark.parametrize("name,data", [
    ("run.exe", b"MZ\x90\x00"),
    ("page.html", b"<script>alert(1)</script>"),
    ("fake.pdf", b"this is not a pdf"),
    ("fake.docx", b"%PDF-1.4"),
])
def test_unsafe_or_mismatched_files_are_refused(client, world, storage, name, data):
    plan = _make(client, world)
    assert _upload(client, world, plan["id"], name, data).status_code == 422
    assert not [p for p in storage.rglob("*") if p.is_file()]


def test_empty_and_oversized_files_are_refused(client, world, storage, monkeypatch):
    from app.routers import lesson_plans

    plan = _make(client, world)
    assert _upload(client, world, plan["id"], "empty.txt", b"").status_code == 422
    monkeypatch.setattr(lesson_plans, "MAX_FILE_BYTES", 100)
    assert _upload(client, world, plan["id"], "big.txt", b"x" * 101).status_code == 413
    assert _upload(client, world, plan["id"], "ok.txt", b"x" * 100).status_code == 201


def test_a_plan_holds_a_limited_number_of_documents(client, world, storage):
    plan = _make(client, world)
    for i in range(5):
        assert _upload(client, world, plan["id"], f"n{i}.txt", b"hello").status_code == 201
    assert _upload(client, world, plan["id"], "n6.txt", b"hello").status_code == 422


def test_filenames_are_cleaned(client, world, storage):
    plan = _make(client, world)
    r = _upload(client, world, plan["id"], "../../etc/passwd.txt", b"hi")
    assert r.status_code == 201
    assert r.json()["filename"] == "passwd.txt"
    assert all(storage in p.parents for p in storage.rglob("*") if p.is_file())


def test_without_storage_uploads_say_so_and_written_plans_still_work(client, world, monkeypatch):
    monkeypatch.setattr(settings, "file_storage_dir", None)
    plan = _make(client, world)
    r = _upload(client, world, plan["id"])
    assert r.status_code == 503
    assert "write the lesson plan" in r.json()["detail"]


def test_deleting_a_plan_removes_its_stored_documents(client, world, storage):
    plan = _make(client, world)
    _upload(client, world, plan["id"])
    assert [p for p in storage.rglob("*") if p.is_file()]
    client.delete(f"{_base(world)}/{plan['id']}", headers=world["asha"])
    assert not [p for p in storage.rglob("*") if p.is_file()]


def test_another_school_cannot_see_or_touch_plans(client, world, storage):
    plan = _make(client, world)
    _, other = signup(client, email="other@x.com")
    other_school = create_school(client, other, name="Other")["id"]
    assert client.get(f"/api/schools/{world['sid']}/lesson-plans", headers=other).status_code == 404
    url = f"/api/schools/{other_school}/lesson-plans/{plan['id']}"
    assert client.get(url, headers=other).status_code == 404
    assert client.post(url + "/review", json={"decision": "approve"}, headers=other).status_code == 404


def test_plan_survives_its_teacher_being_removed(client, world):
    plan = _make(client, world)
    db = SessionLocal()
    try:
        from app.models.lesson_plan import LessonPlan

        db.query(Teacher).filter(Teacher.id == world["asha_id"]).delete()
        row = db.get(LessonPlan, plan["id"])
        row.teacher_id = None  # what ON DELETE SET NULL does on Postgres
        db.commit()
    finally:
        db.close()
    got = client.get(f"{_base(world)}/{plan['id']}", headers=world["admin"]).json()
    assert got["teacher_id"] is None
    assert got["teacher_name"] == "Asha Rao"
