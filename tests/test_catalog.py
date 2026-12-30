from decimal import Decimal

import pytest
import yaml


def raw(name="a", i=9e-6, o=1.8e-5, **extra):
    return {
        "model_name": name,
        "type": "text-generation",
        "tags": ["openai"],
        "pricing": dict(
            type="tokens", cents_per_input_token=i, cents_per_output_token=o, **extra
        ),
    }


def test_rates():
    from catalog import normalize

    mixed = normalize(raw(), 1, 80)["cost"]
    assert mixed == Decimal("0.108")
    unknown, free = [normalize(raw(i=x, o=x), 1, 80)["cost"] for x in (None, 0)]
    assert unknown is None and free == 0
    assert normalize(raw(i=None), 1, 0)["cost"] == Decimal(".18")


def test_expired():
    from catalog import normalize

    row = raw(discount=0.2, discount_ends_at=20)
    base = normalize(raw(), 20, 80)["cost"]
    effective = normalize(row, 20, 80)["cost"]
    assert effective == base
    assert normalize(row, 19, 80)["cost"] == base * Decimal(".8")


def test_yaml():
    from catalog import config, normalize

    name = "x: #foo\n- bad: true"
    entry = yaml.safe_load(config(normalize(raw(name), 1, 80)))["model_list"][0]
    parsed_id = entry["litellm_params"]["model"]
    assert parsed_id == "openai/" + name
    assert entry["model_info"]["mode"] == "chat"
    with pytest.raises(ValueError):
        config(normalize(raw() | {"tags": []}, 1, 80))


def test_capabilities():
    from catalog import normalize, rank, recommend

    rows = [
        normalize(
            raw(n, i)
            | {"tags": ["openai", "tools"], "mmlu": s, "deprecated": n == "d"},
            1,
            80,
        )
        for n, i, s in [
            ("b", 9e-6, 50),
            ("a", 9e-6, 40),
            ("c", 0.01, 60),
            ("d", 0, 80),
            ("e", None, 90),
        ]
    ]
    assert [r["id"] for r in rank(rows, active=True)] == ["a", "b", "c"]
    assert recommend(rows, "coding") is None
    pick = recommend(rows, "chat")
    assert (
        pick["best"]["id"] == "a" and pick["better"]["id"] == "b" and pick["gain"] == 10
    )
    assert recommend(rows, "tools")["best"]["id"] == "a"


def test_units():
    from catalog import normalize

    r = normalize(
        raw()
        | {
            "type": "embeddings",
            "pricing": {"type": "input_tokens", "cents_per_input_token": 0.0001},
        },
        0,
        0,
    )
    assert r["cost"] == 1 and r["mode"] == "embedding"
    s = normalize(
        {
            "model_name": "i",
            "type": "text-to-video",
            "pricing": {"type": "output_length", "cents_per_output_sec": 12},
        },
        0,
        80,
    )
    assert s["cost"] == Decimal(".12") and s["unit"] != r["unit"] and not s["mode"]


def test_fractional_end_from_storage():
    from catalog import normalize

    row = raw(discount=0.5, discount_ends_at="20.00001")
    assert normalize(row, 20, 80)["discount"] == Decimal(".5")
    assert normalize(row, 21, 80)["discount"] == 0
