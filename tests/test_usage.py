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
    for tag in ("json-mode", "json"):
        caps = normalize(raw() | {"tags": ["openai", "tools", tag]}, 1, 80)["caps"]
        assert "json" in caps and "structured" not in caps
        assert not compare(caps=caps)["savings"]
    for changes in [
        {"unit": "seconds"},
        {"caps": ["chat"]},
        {"tokens": 10},
        {"input": None},
        {"active": False},
    ]:
        incompatible = compare(**changes)["savings"]
        assert not incompatible
    for field in ("incoming", "outgoing"):
        snapshot["rows"].append(sample(**{field: None}))
        assert not compare()["savings"]
        snapshot["rows"].pop()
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


def exported(tmp_path, monkeypatch, rows, item):
    from types import SimpleNamespace

    from ops import export_usage as ex

    monkeypatch.setattr(
        ex.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=json.dumps(rows))
    )
    path = tmp_path / "usage.json"
    ex.export(
        path,
        lambda n: {
            "current_page": n,
            "size": 100,
            "total_count": 1,
            "total_pages": 1,
            "data": [item],
        },
    )
    return json.loads(path.read_text())


def test_rejected_id(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from usage import report

    snapshot = exported(
        tmp_path, monkeypatch, [sample(id="invalid@id"), sample(id="")], deployment(1)
    )
    result = report(snapshot, 7, datetime(2026, 12, 2, tzinfo=UTC).timestamp(), [])
    assert [m["requests"] for m in result["models"]] == [1, 1]


def test_host_privacy(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from ops import export_usage as ex
    from usage import report

    monkeypatch.setattr(
        ex,
        "approvals",
        lambda: {("Task-Pro (EU)", "deepinfra", "org/chat", "chat")},
        raising=False,
    )
    item = deployment("opaque-deployment")
    item["model_name"] = "Task-Pro (EU)"
    rows = [
        sample(id="opaque-deployment", alias="private-name"),
        sample(
            id="private-id",
            alias="private-alias",
            upstream="private-model",
            provider="private-provider",
        ),
        sample(id="gone", provider="anthropic"),
    ]
    snapshot = exported(tmp_path, monkeypatch, rows, item)
    assert "private-" not in json.dumps(
        snapshot
    ) and "opaque-deployment" not in json.dumps(snapshot)
    now = datetime(2026, 12, 2, tzinfo=UTC).timestamp()
    for data in [snapshot, snapshot | {"rows": rows}]:
        result = report(data, 7, now, [])
        assert "private-" not in json.dumps(result)
        assert (
            result["total"]["spend"] == 3.75
            and result["providers"]["anthropic"]["requests"] == 1
        )
    assert snapshot["inventory"][0]["alias"] == "Task-Pro (EU)"
    assert report(snapshot, 7, now, [])["models"][0]["requests"] == 1


def test_provider_namespace():
    from ops.export_usage import route

    item = deployment(1)
    item["model_info"]["litellm_provider"] = "openrouter"
    item["litellm_params"] = {"model": "org/model"}
    assert (
        route(item)["provider"] == "openrouter"
        and route(item)["upstream"] == "org/model"
    )
    item["litellm_params"].update(
        model="openai/org/model",
        custom_llm_provider="openai",
        api_base="https://api.deepinfra.com",
    )
    assert (
        route(item)["provider"] == "deepinfra"
        and route(item)["upstream"] == "org/model"
    )


def test_sql_incomplete():
    import sqlite3

    from ops.export_usage import SQL

    db = sqlite3.connect(":memory:")
    expressions = SQL.split("AS failed,")[1].split("AS outgoing")[0]
    query = (
        "SELECT "
        + expressions
        + " FROM (SELECT 5 AS prompt_tokens, 3 AS completion_tokens UNION ALL SELECT ?,?)"
    )
    assert db.execute(query, (None, 0)).fetchone() == (None, 3)
    assert db.execute(query, (0, None)).fetchone() == (5, None)


def test_private_inventory(tmp_path, monkeypatch):
    item = deployment(1)
    item["model_name"] = "private-alias"
    item["litellm_params"] = {"model": "private-provider/private-model"}
    item["model_info"].update(mode="private-mode", input_cost_per_token=0)
    rows = [sample(id="1"), sample(id="gone", provider="private-provider")]
    data = exported(tmp_path, monkeypatch, rows, item)
    assert "private-" not in json.dumps(data)
    model = data["inventory"][0]
    assert model["alias"] == "Μοντέλο 1" and model["provider"] == "unknown"
    assert model["mode"] == model["upstream"] == "" and model["input"] == 0
    assert (
        data["rows"][0]["id"] == model["id"]
        and sum(row["spend"] for row in data["rows"]) == 2.5
    )


def test_approved_wildcard(tmp_path, monkeypatch):
    from ops import export_usage as ex

    item = deployment(1)
    item["model_name"] = "github_copilot/*"
    item["litellm_params"] = {"model": item["model_name"]}
    monkeypatch.setattr(
        ex,
        "approvals",
        lambda: {("github_copilot/*", "github_copilot", "*", "chat")},
        raising=False,
    )
    model = exported(tmp_path, monkeypatch, [sample()], item)["inventory"][0]
    assert model["alias"] == "github_copilot/*" and model["upstream"] == "*"
    item["model_info"]["mode"] = "other"
    assert (
        exported(tmp_path, monkeypatch, [], item)["inventory"][0]["provider"]
        == "unknown"
    )


def test_approval_file(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ops import export_usage as ex

    path = tmp_path / "approved-models.json"
    assert not ex.approvals(path)
    metadata = SimpleNamespace(st_uid=0, st_mode=0o100600, st_size=0)
    monkeypatch.setattr(ex.os, "fstat", lambda fd: metadata)
    entry = ["demo", "local", "demo-chat", "chat"]
    path.write_text(json.dumps([entry]))
    assert ex.approvals(path) == {tuple(entry)}
    metadata.st_mode = 0o100644
    assert not ex.approvals(path)
    metadata.st_mode = 0o100600
    metadata.st_uid = 1000
    assert not ex.approvals(path)
    metadata.st_uid = 0
    path.write_text(json.dumps([entry, ["broken"]]))
    assert not ex.approvals(path)


def test_public_inventory(tmp_path, monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace

    from ops import export_usage as ex

    item = deployment(1)
    item["model_name"] = "org/chat"

    def public(url, timeout):
        assert url == "https://api.deepinfra.com/models/list"
        return BytesIO(
            b'[{"model_name":"org/chat","type":"text-generation","tags":["openai"]}]'
        )

    monkeypatch.setattr(ex, "build_opener", lambda *args: SimpleNamespace(open=public))

    def model():
        return exported(tmp_path, monkeypatch, [], item)["inventory"][0]

    assert model()["alias"] == "org/chat"
    item["model_info"]["mode"] = "private-mode"
    assert model()["provider"] == "unknown"
    item["model_info"]["mode"] = "chat"
    item["model_name"] = "private-alias"
    assert model()["provider"] == "unknown"
    item["model_name"] = "org/chat"

    def offline(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(ex, "build_opener", lambda *args: SimpleNamespace(open=offline))
    assert model()["provider"] == "unknown"
