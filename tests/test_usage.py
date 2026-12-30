import json

import pytest


def deployment(i):
    return {
        "model_name": "shared",
        "model_info": {"id": str(i), "mode": "chat"},
        "litellm_params": {
            "model": "openai/org/chat",
            "api_base": "https://api.deepinfra.com/secret-marker",
            "api_key": "secret-marker",
        },
    }


def test_pages():
    from ops import export_usage as ex

    def page(n):
        return {
            "data": [deployment(i) for i in range((n - 1) * 100, min(100 * n, 101))],
            "current_page": n,
            "total_count": 101,
            "total_pages": 2,
            "size": 100,
        }

    inventory = ex.inventory(page)
    assert len(inventory) == 101
    assert inventory[0]["provider"] == "deepinfra"
    snapshot = {"inventory": inventory}
    assert "secret-marker" not in json.dumps(snapshot)
    with pytest.raises(ValueError):
        ex.inventory(lambda n: dict(page(n), current_page=1))
    with pytest.raises(ValueError):
        ex.inventory(
            lambda n: dict(page(n), data=[deployment(1)] * len(page(n)["data"]))
        )


def test_rates():
    from decimal import Decimal

    from ops.export_usage import route
    from usage import price

    item = deployment(1)
    item["model_info"]["output_cost_per_token"] = 0
    row = route(item)
    unknown, free = row["input"], row["output"]
    assert unknown is None and free == 0
    cost = price(1000000, 100000, 0.10, 0.20)
    assert cost == Decimal("0.12")
    assert price(1, 1, None, 0) is None


def sample(day="2026-12-01", **changes):
    row = {
        "day": day,
        "id": "1",
        "alias": "shared",
        "upstream": "org/chat",
        "provider": "openai",
        "requests": 1,
        "failed": 0,
        "incoming": 1000000,
        "outgoing": 100000,
        "spend": 1.25,
        "ms": 20,
        "samples": 1,
        "last": day + "T05:00:00",
    }
    return row | changes


def test_export(tmp_path, monkeypatch):
    import sqlite3

    from ops import export_usage as ex

    db = sqlite3.connect(":memory:")
    db.execute("create table calls(call_type)")
    db.executemany(
        "insert into calls values (?)",
        [
            (s,)
            for s in (
                "completion",
                "aresponses",
                "atext_completion",
                "mcp_call",
                "admin",
            )
        ],
    )
    assert db.execute(
        "select count(*) from calls where " + ex.PREDICATE
    ).fetchone() == (3,)
    assert (
        ex.PREDICATE in ex.SQL and "BEGIN READ ONLY" in ex.SQL and "GROUP BY" in ex.SQL
    )

    def execute(args, **kwargs):
        assert kwargs["input"] == ex.SQL and kwargs["cwd"] == "/opt/litellm"
        return type(
            "Result",
            (),
            {
                "stdout": json.dumps(
                    [sample(extra="secret-marker", alias="https://private.invalid")]
                )
            },
        )

    monkeypatch.setattr(ex.subprocess, "run", execute)
    path = tmp_path / "usage.json"
    ex.export(
        path,
        lambda n: {
            "current_page": n,
            "total_pages": 1,
            "size": 100,
            "total_count": 1,
            "data": [deployment(1)],
        },
    )
    saved = path.read_text()
    assert "secret-marker" not in saved and "private.invalid" not in saved
    assert json.loads(saved)["rows"][0]["requests"] == 1
    with pytest.raises(ValueError):
        ex.export(path, lambda n: json.loads("bad"))
    assert path.read_text() == saved


def test_rollup():
    from datetime import UTC, datetime

    from ops.export_usage import route
    from usage import report

    now = datetime(2026, 12, 2, tzinfo=UTC).timestamp()
    items = [route(deployment(i)) for i in range(3)]
    items[2].update(provider="local", wrapper="local", alias="other")
    rows = [
        sample(),
        sample("2026-11-30", id="gone", failed=1, provider="local"),
        sample(id="", upstream=""),
        sample("2026-11-25"),
    ]
    result = report({"generated": now, "inventory": items, "rows": rows}, 7, now, [])
    total = result["total"]
    assert total["requests"] == 3
    assert total["failed"] == 1 and total["latency"] == 20
    assert len(result["monthly"]) == 2 and len(result["daily"]) == 7
    assert set(result["providers"]) == {"deepinfra", "local", "openai"}
    assert [m["requests"] for m in result["models"]] == [0, 1, 0, 1, 1]
    assert not result["models"][-1]["installed"]


def test_comparison():
    from datetime import UTC, datetime

    from test_catalog import raw

    from catalog import normalize
    from ops.export_usage import route
    from usage import report

    now = datetime(2026, 12, 2, tzinfo=UTC).timestamp()
    source = normalize(
        raw("org/chat")
        | {"tags": ["openai", "tools", "structured-output"], "max_tokens": 100},
        1,
        80,
    )
    assert source["category"] == "Γλώσσα" and "structured" in source["caps"]
    assert normalize(raw() | {"tags": ["ocr"]}, 1, 80)["category"] == "Όραση"
    snapshot = {
        "generated": now,
        "inventory": [route(deployment(1))],
        "rows": [sample()],
    }

    def compare(**changes):
        return report(
            snapshot, 30, now, [source, source | {"id": "alternative"} | changes]
        )

    assert compare()["savings"][0]["target"] == "alternative"
    for changes in [
        {"unit": "seconds"},
        {"caps": ["chat"]},
        {"tokens": 10},
        {"input": None},
        {"active": False},
    ]:
        incompatible = compare(**changes)["savings"]
        assert not incompatible
    snapshot["generated"] -= 1000
    result = compare()
    stale, savings = result["stale"], result["savings"]
    assert stale and not savings


def test_usage_endpoint(tmp_path, monkeypatch):
    import time
    from datetime import UTC, datetime

    import httpx

    path = tmp_path / "usage.json"
    monkeypatch.setenv("USAGE_PATH", str(path))
    from fastapi.testclient import TestClient
    from test_catalog import raw

    from app import create
    from monitor import Monitor

    with TestClient(
        create(Monitor(tmp_path / "db", lambda: [raw()]), "test", "token")
    ) as client:
        assert client.get("/api/usage").status_code == 401
        assert (
            client.get(
                "/api/usage", headers={"Authorization": "Bearer token"}
            ).status_code
            == 401
        )
        client.auth = httpx.BasicAuth("admin", "test")
        assert client.get("/api/usage?days=8").status_code == 422
        assert client.get("/api/usage").json()["stale"]
        path.write_text(
            json.dumps(
                {
                    "generated": time.time(),
                    "inventory": [],
                    "rows": [sample(datetime.now(UTC).date().isoformat())],
                }
            )
        )
        assert client.get("/api/usage?days=90").json()["total"]["requests"] == 1


def test_packaging():
    from pathlib import Path

    assert "./reports:/reports:ro" in Path("compose.yaml").read_text()
    assert "usage.py" in Path("Dockerfile").read_text()
    assert "OnUnitActiveSec=5min" in Path("ops/deepecheck-usage.timer").read_text()
    assert (
        "python3 /opt/deepecheck/ops/export_usage.py"
        in Path("ops/deepecheck-usage.service").read_text()
    )


def test_private_fields_not_forwarded():
    from ops.export_usage import route
    from usage import report

    inventory = [route(deployment(1)) | {"api_key": "secret-marker"}]
    result = report({"generated": 1, "inventory": inventory, "rows": []}, 7, 1, [])
    assert "secret-marker" not in json.dumps(result)
