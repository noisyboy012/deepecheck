import base64
import hmac
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from decimal import Decimal

import httpx

from catalog import normalize, rank

SOURCE = "https://api.deepinfra.com/models/list"
LABELS = dict(
    missing="Πιθανή αφαίρεση",
    absent="Επιβεβαιωμένη απουσία από κατάλογο",
    cancel="Ανάκληση",
    **{"return": "Επανεμφάνιση"},
    deprecated="Κατάργηση ή αντικατάσταση",
    failure="Πρόβλημα καταλόγου",
    summary="Σύνοψη τιμών",
    price="Τιμή",
    new="Νέο",
)


def dump(obj):
    return json.dumps(obj, default=str, ensure_ascii=False, allow_nan=False)


def fetch():
    response = httpx.get(SOURCE, timeout=20)
    response.raise_for_status()
    return json.loads(response.content, parse_float=Decimal)


def message(event):
    title = f"DeepECheck · {LABELS[event['kind']]}"
    if event["kind"] != "summary":
        rep = event.get("replacement")
        suffix = f" · Αντικατάσταση: {rep}" if rep else ""
        return (
            f"{title} · {event['model']} · {dump(event['before'])} → {dump(event['after'])}{suffix}"
        )[:3000]
    text = f"{title} · {dump(event['before'])}"
    changes = sorted(event["after"], key=lambda item: "category" not in item)
    details = f" · Πλήρη στοιχεία: Ιστορικό #{event['id']}"
    omitted = 0
    reserve = len(f"\nΠαραλείφθηκαν: {len(changes)}{details}")
    for item in changes:
        if "category" in item:
            line = f"Φθηνότερο {dump(item['category'])}: {dump(item['before'])} → {dump(item['after'])} (Δ {item['delta']} USD)"
        else:
            line = f"{item['direction']} {dump(item['model'])}: {dump(item['before'])} → {dump(item['after'])}"
        if len(text) + 1 + len(line) + reserve <= 3000:
            text += "\n" + line
        else:
            omitted += 1
    if omitted:
        text += f"\nΠαραλείφθηκαν: {omitted}{details}"
    return text


def signed(event, now, secret):
    key = (
        base64.b64decode(secret[6:], validate=True)
        if secret.startswith("whsec_")
        else secret.encode()
    )
    if not key.strip(b"\0"):
        raise ValueError("empty signing key")
    body = dump({"message": message(event), "event": event}).encode()
    uid = event["id"]
    digest = hmac.digest(key, f"{uid}.{now}.".encode() + body, "sha256")
    return body, {
        "Content-Type": "application/json",
        "webhook-id": uid,
        "webhook-timestamp": str(now),
        "webhook-signature": "v1," + base64.b64encode(digest).decode(),
    }


def webhook(url, secret):
    def send(event, now):
        body, headers = signed(event, now, secret)
        httpx.post(url, content=body, headers=headers, timeout=5).raise_for_status()

    return send if url and secret else None


def index(snapshot, mix):
    return {
        r["model_name"]: normalize(r, snapshot["time"], mix) for r in snapshot["rows"]
    }


def rates(r):
    return {k: r[k] for k in ("type", "unit", "input", "output", "cost")}


def direction(prev, row):
    if not prev:
        return "νέο"
    if (
        prev["unit"] == row["unit"]
        and prev["type"] == row["type"]
        and None not in (prev["cost"], row["cost"])
    ):
        if row["cost"] > prev["cost"]:
            return "αύξηση"
        if row["cost"] < prev["cost"]:
            return "μείωση"
    return "αλλαγή χρέωσης"


def summary(old, current, absent_at_start=()):
    changes = []
    for name, r in current.items():
        prev = old.get(name)
        if prev is None and name in absent_at_start:
            continue
        if prev is None or rates(prev) != rates(r):
            changes.append(
                {
                    "model": name,
                    "direction": direction(prev, r),
                    "before": rates(prev) if prev else None,
                    "after": rates(r),
                }
            )

    def winners(rows):
        result = {}
        for r in rank(rows.values(), True):
            result.setdefault((r["type"], r["unit"]), r)
        return result

    prior = winners(old)
    for group, r in winners(current).items():
        p = prior.get(group)
        if p and p["id"] != r["id"]:
            changes.append(
                {
                    "category": group,
                    "before": p["id"],
                    "after": r["id"],
                    "delta": r["cost"] - p["cost"],
                }
            )
    return changes


class Monitor:
    def __init__(self, path, load=fetch, send=None):
        self.path, self.load, self.send = path, load, send
        self.lock = threading.Lock()
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY,data TEXT);CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,ts INTEGER,model TEXT,kind TEXT,data TEXT,due INTEGER,tries INTEGER DEFAULT 0);CREATE INDEX IF NOT EXISTS pending ON events(due);"
            )
            db.execute(
                "INSERT OR IGNORE INTO state VALUES(1,?)",
                (
                    dump(
                        {
                            "last": None,
                            "availability": 0,
                            "price": 0,
                            "minutes": 60,
                            "mix": 80,
                            "failures": 0,
                            "retry": 0,
                            "missing": {},
                            "review": None,
                            "current": {"rows": [], "time": 0},
                            "baseline": None,
                        }
                    ),
                ),
            )

    def read(self, db):
        return json.loads(db.execute("SELECT data FROM state").fetchone()[0])

    def save(self, db, s):
        db.execute("UPDATE state SET data=?", (dump(s),))

    def history(self, model="", limit=100, offset=0, prices=False):
        with closing(sqlite3.connect(self.path)) as db:
            return [
                json.loads(x[0])
                for x in db.execute(
                    "SELECT data FROM events WHERE (?='' OR model=?) AND (?=0 OR kind='price') ORDER BY rowid DESC LIMIT ? OFFSET ?",
                    (model, model, prices, limit, offset),
                )
            ]

    def deadline(self, s):
        return s["retry"] or min(
            s["availability"],
            s["price"],
            *(v for v in s["missing"].values() if v is not None),
        )

    def state(self, now=None):
        with closing(sqlite3.connect(self.path)) as db:
            s = self.read(db)
            pending = db.execute(
                "SELECT count(*) FROM events WHERE due IS NOT NULL"
            ).fetchone()[0]
        s.pop("baseline")
        s.pop("last_known", None)
        if now is not None:
            s["current"]["time"] = now
        s.update(
            next=self.deadline(s),
            stale=bool(
                s["failures"]
                or s["last"] is None
                or (now is not None and now > s["availability"] + 30)
            ),
            connected=bool(self.send),
            pending=pending,
            models=rank(index(s.pop("current"), s["mix"]).values()),
        )
        if s["review"]:
            s["review"].pop("snapshot")
        return s

    def settings(self, mix, minutes, now):
        if not 0 <= mix <= 100 or minutes < 5:
            raise ValueError("settings")
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            s = self.read(db)
            if minutes != s["minutes"]:
                s["price"] = now + 60 * minutes
            s.update(mix=mix, minutes=minutes)
            self.save(db, s)

    def emit(self, db, now, kind, model, before, after, replacement=None):
        uid = uuid.uuid4().hex
        event = {
            "id": uid,
            "time": now,
            "source": SOURCE,
            "kind": kind,
            "model": model,
            "before": before,
            "after": after,
            "replacement": replacement,
        }
        due = now if self.send and kind not in ("price", "new") else None
        db.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?,0)",
            (uid, now, model, kind, dump(event), due),
        )

    def accept(self, key, now):
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            s = self.read(db)
            review = s["review"]
            if not review or review["key"] != key:
                raise ValueError("review expired")
            self.observe(db, s, review["snapshot"], now)
            self.save(db, s)

    def observe(self, db, s, snap, now):
        mix = s["mix"]
        old = index(s["current"], mix)
        current = index(snap, mix)
        missing = s["missing"]
        if s["baseline"]:
            s["baseline"].setdefault("absent", list(missing))
        # Older databases may still have the missing record in their price baseline.
        if "last_known" not in s:
            baseline = s["baseline"]
            s["last_known"] = (
                {
                    r["model_name"]: {"row": r, "time": baseline["time"]}
                    for r in baseline["rows"]
                    if r["model_name"] in missing
                }
                if baseline
                else {}
            )
        known = s["last_known"]
        for row in s["current"]["rows"]:
            if row["model_name"] not in current:
                known[row["model_name"]] = {"row": row, "time": s["current"]["time"]}
        for name in sorted(old.keys() - current.keys()):
            missing[name] = now + 60
            self.emit(
                db, now, "missing", name, "present", "pending", old[name]["replacement"]
            )
        for name, due in list(missing.items()):
            if name in current:
                self.emit(
                    db,
                    now,
                    "return" if due is None else "cancel",
                    name,
                    "absent" if due is None else "pending",
                    "present",
                    current[name]["replacement"],
                )
                del missing[name]
                previous = known.pop(name, None)
                if previous:
                    old[name] = normalize(previous["row"], previous["time"], mix)
            elif due is not None and now >= due:
                missing[name] = None
                rep = known.get(name, {}).get("row", {}).get("replaced_by")
                self.emit(db, now, "absent", name, "pending", "absent", rep)
        if old:
            for name, r in current.items():
                p = old.get(name)
                rep = r["replacement"]

                def flags(row):
                    return [row["deprecated"], row["replacement"]] if row else None

                if (r["deprecated"] or rep) and flags(p) != flags(r):
                    self.emit(db, now, "deprecated", name, flags(p), flags(r), rep)
                if p and rates(p) != rates(r):
                    self.emit(db, now, "price", name, rates(p), rates(r), rep)
        if not s["baseline"] or now >= s["price"]:
            if s["baseline"]:
                changes = summary(
                    index(s["baseline"], mix), current, s["baseline"]["absent"]
                )
                if changes:
                    self.emit(
                        db,
                        now,
                        "summary",
                        "",
                        {"time": s["baseline"]["time"], "mix": mix},
                        changes,
                    )
            s.update(
                baseline={**snap, "absent": list(missing)},
                price=now + s["minutes"] * 60,
            )
        if now >= s["availability"]:
            s["availability"] = now + 300
        s.update(current=snap, last=snap["time"], review=None, failures=0, retry=0)

    def poll(self, db, s, now):
        review = None
        try:
            rows = self.load()
            if not isinstance(rows, list) or not rows:
                raise ValueError("empty")
            snap = {"rows": rows, "time": now}
            new = index(snap, s["mix"])
            dump(snap).encode()
            if len(new) != len(rows):
                raise ValueError("duplicate")
            previous = index(s["current"], s["mix"])
            lost = sorted(previous.keys() - new.keys())
            if len(lost) * 10 > len(previous):
                review = {"key": uuid.uuid4().hex, "lost": lost, "snapshot": snap}
                raise ValueError("partial")
        except (
            httpx.HTTPError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            AttributeError,
        ):
            s["failures"] += 1
            s.update(
                review=review, retry=now + min(300, 30 * 2 ** min(4, s["failures"] - 1))
            )
            if s["failures"] == 3:
                self.emit(
                    db,
                    now,
                    "failure",
                    "",
                    s["last"],
                    "partial" if review else "invalid",
                )
        else:
            self.observe(db, s, snap, now)
        self.save(db, s)
        db.execute(
            "DELETE FROM events WHERE ts<? AND due IS NULL", (now - 365 * 86400,)
        )

    def tick(self, now: int, force=False) -> None:
        with self.lock, closing(sqlite3.connect(self.path)) as db:
            with db:
                s = self.read(db)
                if force or now >= self.deadline(s):
                    self.poll(db, s, now)
            if self.send:
                for uid, data, tries in db.execute(
                    """SELECT e.id,e.data,e.tries FROM events e
                    WHERE e.due<=? AND NOT EXISTS (
                        SELECT 1 FROM events prior WHERE prior.model=e.model
                        AND (e.model<>'' OR prior.kind=e.kind)
                        AND prior.rowid<e.rowid AND prior.due IS NOT NULL
                    ) ORDER BY e.due,e.rowid LIMIT 4""",
                    (now,),
                ).fetchall():
                    try:
                        self.send(json.loads(data), now)
                    except (httpx.HTTPError, OSError, ValueError):
                        due = now + min(3600, 30 * 2 ** min(7, tries))
                    else:
                        due = None
                    with db:
                        db.execute(
                            "UPDATE events SET due=?,tries=tries+1 WHERE id=?",
                            (due, uid),
                        )
