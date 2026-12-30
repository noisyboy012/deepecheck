from decimal import Decimal

import catalog


def model(name, cost, kind="text-generation", unit="1M tokens"):
    return {
        "id": name,
        "cost": cost,
        "input": cost,
        "output": 0,
        "active": True,
        "type": kind,
        "category": catalog.category(kind, []),
        "unit": unit,
    }


def test_picks():
    rows = [model(f"org/A-Flash-{n}", n) for n in (10, 2, 0, 1, None)]
    rows += [model("org/Gone-Flash", 0) | {"active": False}, model("org/notflash", 0)]
    rows += [
        model("Cloudflare/clef-flash", 0, "decision") | {"input": Decimal("0.1")},
        model("a", 1, "decision") | {"input": Decimal("0.01")},
        model("b", 2, "decision"),
    ]
    rows += [
        model("Qwen/Qwen4-Max", 1),
        model("google/gemini-3.1-pro", 2),
        model("moonshotai/Kimi-K3", 0),
        model("zai-org/GLM-5.3", 4),
    ]
    rows += [model(f"i{n}", n, "text-to-image", "image") for n in (3, 2, 1)] + [
        model("t", 0, "text-to-image", "sec")
    ]
    groups = catalog.picks(rows)
    assert [g["ids"] for g in groups[:3]] == [
        ["org/A-Flash-0", "org/A-Flash-1", "org/A-Flash-2"],
        ["moonshotai/Kimi-K3", "Qwen/Qwen4-Max", "google/gemini-3.1-pro"],
        ["a", "Cloudflare/clef-flash"],
    ]
    assert sorted(g["ids"] for g in groups[3:]) == [
        ["i1", "i2"],
        ["org/notflash"],
        ["t"],
    ]
