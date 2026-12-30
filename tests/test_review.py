import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from test_catalog import raw

from monitor import Monitor, webhook


def test_expiry_between_checks(tmp_path):
    rows = [raw(discount=0.5, discount_ends_at=100)]
    m = Monitor(tmp_path / "db", lambda: rows)
    m.tick(1)
    assert m.state(100)["models"][0]["discount"] == 0
    assert m.state(500)["stale"]
    m.tick(301)
    assert m.history()[0]["kind"] == "price"


def test_invalid_and_recovery(tmp_path):
    rows = [raw()]
    m = Monitor(tmp_path / "db", lambda: rows)
    m.tick(1)
    rows[0]["pricing"] = []
    m.tick(301)
    assert m.state()["stale"]
    rows.clear()
    m.tick(331)
    assert m.state()["last"] == 1
    rows.append(raw())
    m.tick(391)
    assert not m.state()["stale"] and not m.history()


def test_summary_direction(tmp_path):
    rows = [raw()]
    m = Monitor(tmp_path / "db", lambda: rows)
    m.tick(1)
    rows[0] = raw(i=0.01)
    m.tick(3601)
    assert m.history()[0]["after"][0]["direction"] == "αύξηση"


def test_local_webhook(tmp_path):
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(
                (
                    self.headers["webhook-id"],
                    self.rfile.read(int(self.headers["Content-Length"])),
                )
            )
            self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        t = threading.Thread(target=server.serve_forever)
        t.start()
        try:
            rows = [raw()]
            send = webhook(f"http://127.0.0.1:{server.server_port}/", "fixture")
            m = Monitor(tmp_path / "db", lambda: rows, send)
            m.tick(1)
            rows[0]["deprecated"] = True
            m.tick(301)
            m.tick(601)
            assert len(received) == 1 and received[0][0] == m.history()[0]["id"]
        finally:
            server.shutdown()
            t.join()
