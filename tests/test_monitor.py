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


def test_fractional_restart(tmp_path):
    from decimal import Decimal

    from monitor import Monitor

    rows = [raw(discount=0.5, discount_ends_at=Decimal("300.5"))]
    Monitor(tmp_path / "db", lambda: rows).tick(0)
    m = Monitor(tmp_path / "db", lambda: rows)
    assert m.state(300)["models"][0]["discount"] == Decimal(".5")
    m.tick(3600)
    assert [e["kind"] for e in m.history()] == ["summary", "price"]


def test_failure_bypasses_delayed_summary(tmp_path):
    delivered = []

    def send(event, now):
        if event["kind"] == "summary" and now < 3630:
            raise TimeoutError
        delivered.append((event["kind"], now))

    m, rows, restart = setup(tmp_path, send)
    rows.append(raw("new"))
    m.tick(3600)
    assert m.state()["pending"] == 1
    rows.clear()
    for now in (3601, 3602, 3603):
        m.tick(now, force=True)
    assert delivered == [("failure", 3603)]
    restart().tick(3630)
    assert delivered == [("failure", 3603), ("summary", 3630)]


def test_ordered_retry(tmp_path):
    delivered = []

    def send(event, now):
        if event["kind"] == "missing" and now < 390:
            raise TimeoutError
        delivered.append((event["model"], event["kind"]))

    m, rows, restart = setup(tmp_path, send)
    removed = rows.pop()
    m.tick(300)
    m.tick(330)
    rows.append(removed)
    rows[1]["deprecated"] = True
    restart().tick(360)
    assert delivered == [("1", "deprecated")]
    restart().tick(390)
    restart().tick(391)
    assert delivered[1:] == [("9", "missing"), ("9", "cancel")]


def test_baseline_gap(tmp_path):
    m, rows, restart = setup(tmp_path)
    removed = rows.pop()
    m.tick(3600)
    m.tick(3660)
    rows.extend([removed, raw("real-new")])
    restart().tick(3900)
    m = restart()
    m.tick(7200)
    digest = m.history()[0]
    assert digest["kind"] == "summary"
    assert [c["model"] for c in digest["after"] if c.get("direction") == "νέο"] == [
        "real-new"
    ]


def test_last_known_absent(tmp_path):
    m, rows, restart = setup(tmp_path)
    rows[-1]["replaced_by"] = "next"
    m.tick(300)
    removed = rows.pop()
    m.tick(3600)
    m = restart()
    m.tick(3660)
    assert m.history("9")[0]["replacement"] == "next"
    assert all(r["id"] != "9" for r in m.state()["models"])
    removed["pricing"]["cents_per_input_token"] = 0
    rows.append(removed)
    m = restart()
    m.tick(3900)
    assert [e["kind"] for e in m.history("9")] == [
        "price",
        "return",
        "absent",
        "missing",
        "deprecated",
    ]
    assert float(m.history("9")[0]["before"]["input"]) == 0.09
    assert float(m.history("9")[0]["after"]["input"]) == 0


def test_last_known_legacy(tmp_path):
    import sqlite3
    from contextlib import closing

    m, rows, restart = setup(tmp_path)
    rows.pop()
    m.tick(300)
    with closing(sqlite3.connect(tmp_path / "db")) as db, db:
        state = m.read(db)
        state.pop("last_known", None)
        state["baseline"].pop("absent", None)
        m.save(db, state)
    rows.append(raw("9", 0))
    m = restart()
    m.tick(360)
    assert [e["kind"] for e in m.history("9")] == ["price", "cancel", "missing"]


def test_digest_priority(tmp_path):
    from monitor import signed

    m, rows, _ = setup(tmp_path)
    rows.extend(raw("ordinary-" + str(i) + "x" * 90) for i in range(100))
    rows.append(raw("winner", 0, 0))
    m.tick(3600)
    event = m.history()[0]
    body, _ = signed(event, 3600, "fixture")
    payload = json.loads(body)
    msg = payload["message"]
    assert len(msg) <= 3000 and payload["event"] == event
    assert msg.index("winner") < msg.index("ordinary-")
    shown = sum(line.startswith(("Φθηνότερο ", "νέο ")) for line in msg.splitlines())
    assert f"Παραλείφθηκαν: {len(event['after']) - shown}" in msg
    assert "Ιστορικό" in msg and event["id"] in msg
