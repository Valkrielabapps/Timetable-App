"""
API responses are compressed for a browser that accepts it - a school's
timetable is close to a megabyte of repetitive JSON, most of the wait when
the Timetable tab opens.
"""


def test_a_large_response_is_compressed(client):
    r = client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"
    assert r.json()["openapi"]  # still readable once unpacked


def test_nothing_is_compressed_for_a_client_that_doesnt_ask(client):
    r = client.get("/openapi.json", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in r.headers
