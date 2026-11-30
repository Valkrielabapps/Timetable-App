"""
Sam's feedback and recovery: a thumbs down reaches the admin page's
Problems list with the question and answer; a thumbs up doesn't. Sam
explains timetable words and knows when to send people to support.
"""
from app.core.database import SessionLocal
from app.models.problems import ProblemEvent
from app.services import sam
from tests.test_sam_actions_more import s  # noqa: F401


def test_a_thumbs_down_is_logged_with_the_question_and_answer(client, s):
    url = f"/api/schools/{s.sid}/sam/feedback"
    assert client.post(url, headers=s.h, json={"helpful": True, "question": "q", "reply": "a"}).status_code == 204
    r = client.post(url, headers=s.h, json={"helpful": False, "reason": "unclear", "comment": "too short",
                                             "question": "Where do I add teachers?", "reply": "Go to Teachers.", "screen": "teachers"})
    assert r.status_code == 204
    db = SessionLocal()
    try:
        (ev,) = db.query(ProblemEvent).filter_by(kind="sam_feedback").all()
        assert ev.summary == "Unclear: Where do I add teachers?"
        assert ev.school_id == s.sid
        assert ev.detail["reply"] == "Go to Teachers." and ev.detail["comment"] == "too short"
    finally:
        db.close()


def test_strangers_cant_send_feedback(client, s):
    from tests.conftest import signup
    _, other = signup(client, email="x@x.com")
    assert client.post(f"/api/schools/{s.sid}/sam/feedback", headers=other, json={"helpful": False}).status_code == 404


def test_the_guide_explains_words_and_when_to_contact_support():
    assert "## Words people may not know" in sam.GUIDE
    assert "Elective block:" in sam.GUIDE and "Lock a lesson:" in sam.GUIDE
    assert "Send people to support (offer a ticket) when" in sam.GUIDE
