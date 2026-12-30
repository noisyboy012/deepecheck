import base64
import hmac
import json

from test_catalog import raw


def setup(tmp_path, send=None):
    from monitor import Monitor

    rows = [raw(str(n)) for n in range(10)]

    def restart():
        return Monitor(tmp_path / "db", lambda: rows, send)

    m = restart()
    m.tick(0)
    assert not m.history()
    return m, rows, restart


def test_mix(tmp_path):
    m, _rows, restart = setup(tmp_path)
    m.settings(20, 60, 1)
    m = restart()
    m.tick(3600)
    events = m.history()
    assert not events
    assert m.state()["mix"] == 20


def test_partial(tmp_path):
    m, rows, _ = setup(tmp_path)
    previous = m.state()["models"]
    del rows[:2]
    m.tick(300)
    snapshot = m.state()["models"]
    assert snapshot == previous
    assert m.state()["stale"] and not m.history()
    m.tick(330)
    m.tick(390)
    m.tick(510)
    assert [e["kind"] for e in m.history()] == ["failure"]
    m.accept(m.state()["review"]["key"], 511)
    assert len(m.state()["models"]) == 8


def test_absence(tmp_path):
    m, rows, restart = setup(tmp_path)
    a = rows.pop()
    m.tick(300)
    m = restart()
    m.tick(359)
    assert len(m.history()) == 1
    m.tick(360)
    rows.append(a)
    m.tick(600)
    rows.pop()
    m.tick(900)
    rows.append(a)
    m.tick(960)
    assert [e["kind"] for e in m.history()] == [
        "cancel",
        "missing",
        "return",
        "absent",
        "missing",
    ]


def test_period(tmp_path):
    m, rows, restart = setup(tmp_path)
    rows[0] = raw("0", 0.01)
    m.tick(300)
    m = restart()
    rows[0] = raw("0")
    m.tick(3600)
    assert [e["kind"] for e in m.history()] == ["price", "price"]
    rows.append(raw("new", 0))
    m.tick(7200)
    assert m.history()[0]["kind"] == "summary" and "new" in str(m.history()[0]["after"])
    m.tick(366 * 86400)
    assert not m.history()


def test_retry(tmp_path):
    delivered_ids = []
    attempts = []

    def send(event, now):
        attempts.append(event["id"])
        if len(attempts) == 1:
            raise TimeoutError
        delivered_ids.append(event["id"])

    m, rows, restart = setup(tmp_path, send)
    rows[0]["replaced_by"] = "other"
    m.tick(300)
    event_id = m.history()[0]["id"]
    m = restart()
    m.tick(360)
    restart().tick(600)
    assert delivered_ids == [event_id]
    assert attempts == [event_id, event_id]


def test_signature():
    from monitor import signed

    body, headers = signed(
        {"id": "abc", "kind": "missing", "model": "α", "before": 1, "after": None},
        123,
        "example",
    )
    assert (
        headers["webhook-signature"]
        == "v1,"
        + base64.b64encode(
            hmac.digest(b"example", b"abc.123." + body, "sha256")
        ).decode()
    )
    assert headers["webhook-id"] == "abc" and "α" in json.loads(body)["message"]
