import re
from decimal import Decimal as D

import yaml

UNITS = {
    "input_length": ("input_sec", "δευτ. εισόδου"),
    "output_length": ("output_sec", "δευτ. εξόδου"),
    "time": ("sec", "δευτ."),
    "input_character_length": ("input_chars", "χαρακτήρα"),
    "image_units": ("image_unit", "μονάδα εικόνας"),
    "frame_units": ("frame_unit", "μονάδα καρέ"),
}
TASKS = ("chat", "coding", "reasoning", "tools", "vision", "embeddings")


def number(v):
    if v is None:
        return None
    x = D(str(v))
    if not x.is_finite() or x < 0 or x > 10**12:
        raise ValueError("rate")
    return x


def category(kind, caps):
    if kind == "text-generation":
        return "Όραση" if "vision" in caps else "Γλώσσα"
    for term, name in [
        ("embedding", "Embeddings/RAG"),
        ("rerank", "Embeddings/RAG"),
        ("classification", "Ταξινόμηση"),
        ("video", "Βίντεο"),
        ("audio", "Ήχος"),
        ("speech", "Ήχος"),
        ("image-to-text", "Όραση"),
        ("ocr", "Όραση"),
        ("image", "Εικόνα"),
    ]:
        if term in kind:
            return name
    return "Άλλα"


def normalize(raw: dict, now: int, mix: int) -> dict:
    name, kind = raw["model_name"], raw["type"]
    if not all(isinstance(s, str) and s.strip() for s in (name, kind)):
        raise ValueError("identity")
    p = raw.get("pricing")
    if p is None:
        p = {}
    if not isinstance(p, dict):
        raise TypeError("pricing")
    scheme = p.get("type")
    discount = number(p.get("discount")) or D(0)
    end = number(p.get("discount_ends_at"))
    if discount > 1:
        raise ValueError("discount")
    if end is not None and now >= end:
        discount = D(0)

    def rate(key, scale=10000):
        n = number(p.get("cents_per_" + key))
        return None if n is None else n * scale

    a, b = rate("input_token"), rate("output_token")
    unit = "1M tokens"
    if scheme == "tokens" or (not scheme and kind == "text-generation"):
        base = (
            None
            if (mix and a is None) or (mix < 100 and b is None)
            else ((a or D(0)) * mix + (b or D(0)) * (100 - mix)) / 100
        )
    elif scheme == "input_tokens" or kind == "embeddings":
        base = a
        unit = "1M εισόδου"
    else:
        key, unit = UNITS.get(scheme, ("unknown", "—"))
        base = rate(key, D(".01"))
    tags = raw.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("tags")
    mode = None
    caps = []
    if kind == "text-generation":
        caps = [t for t in TASKS[:-1] if t in tags]
        if "openai" in tags and "completion" not in tags:
            mode = "chat"
            caps.append("chat")
        if "input-image" in tags or "ocr" in tags:
            caps.append("vision")
    elif kind == "embeddings":
        caps = ["embeddings"]
        mode = "embedding" if "openai" in tags else None
    for tag, cap in [
        ("structured-output", "structured"),
        ("json-mode", "json"),
        ("json", "json"),
        ("function-calling", "tools"),
        ("ocr", "ocr"),
    ]:
        if tag in tags:
            caps.append(cap)
    tokens = raw.get("max_tokens")
    replacement = raw.get("replaced_by")
    if (
        tokens is not None
        and type(tokens) != int
        or replacement is not None
        and not isinstance(replacement, str)
    ):
        raise ValueError("metadata")

    def apply(x):
        return x * (1 - discount) if x is not None else None

    return {
        "id": name,
        "type": kind,
        "category": category(kind, caps),
        "family": name.split("/")[-1].split("-")[0],
        "publisher": name.split("/")[0] if "/" in name else "DeepInfra",
        "unit": unit,
        "mode": mode,
        "caps": sorted(set(caps)),
        "tokens": tokens,
        "mmlu": number(raw.get("mmlu")),
        "deprecated": bool(raw.get("deprecated")),
        "replacement": replacement,
        "active": not (
            raw.get("deprecated") or replacement or raw.get("active") is False
        ),
        "base": base,
        "discount": discount,
        "end": end,
        "input": apply(a),
        "output": apply(b),
        "cost": apply(base),
        "special": {
            k: v
            for k, v in p.items()
            if v is not None
            and (
                k.startswith(("rate_", "service_", "default_", "explicit_"))
                or k in ("short", "full", "table", "cents_per_image_token")
            )
        },
    }


FRONTIER = re.compile(
    r"anthropic/claude-(?:opus|sonnet)-[45](?:-\d+)*|google/gemini-[\d.]+-pro|"
    r"deepseek-ai/DeepSeek-V4(?:\.\d+)?-Pro(?:-\d+)?|Qwen/Qwen[\d.]+-Max|"
    r"moonshotai/Kimi-K3(?:\.\d+)?(?:-Pro)?|zai-org/GLM-5(?:\.\d+)?|"
    r"XiaomiMiMo/MiMo-V[\d.]+-Pro|MiniMaxAI/MiniMax-M3|ByteDance/Seed-[\d.]+-pro|"
    r"nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B",
    re.IGNORECASE,
)


def picks(rows):
    primary = [
        ("Flash", "1M tokens"),
        ("Frontier", "1M tokens"),
        ("Decision", "1M εισόδου"),
    ]
    groups = {k: [] for k in primary}
    names = {
        "embeddings": "Embeddings",
        "reranker": "Reranking",
        "text-to-speech": "Σύνθεση φωνής",
        "automatic-speech-recognition": "Αναγνώριση ομιλίας",
        "text-to-music": "Μουσική",
        "text-to-image": "Εικόνα",
        "text-to-video": "Βίντεο",
        "zero-shot-image-classification": "Ταξινόμηση εικόνας",
    }
    for r in rows:
        if not r["active"]:
            continue
        kind, name, cost = r["type"], r["id"], r["cost"]
        key = (names.get(kind, kind), r["unit"])
        if kind == "decision" and r["unit"] in ("1M tokens", "1M εισόδου"):
            key, cost = primary[2], r["input"]
        elif kind == "text-generation" and r["unit"] == "1M tokens":
            if re.search(
                r"(?<![a-z0-9])flash(?![a-z0-9])", name.split("/")[-1], re.IGNORECASE
            ):
                key = primary[0]
            elif FRONTIER.fullmatch(name):
                key = primary[1]
            else:
                key = (r["category"], r["unit"])
        if cost is not None:
            groups.setdefault(key, []).append((cost, name))
    return [
        {
            "title": k[0],
            "unit": k[1],
            "ids": [n for _, n in sorted(groups[k])[: 3 if k in primary[:2] else 2]],
        }
        for k in primary + sorted(set(groups) - set(primary))
    ]


def rank(rows, active=False, task="", minimum=0, kind=""):
    return sorted(
        (
            r
            for r in rows
            if (not kind or kind == r["type"])
            and (not active or r["active"] and r["cost"] is not None)
            and (not task or task in r["caps"])
            and (r["tokens"] or 0) >= minimum
        ),
        key=lambda r: (r["type"], r["unit"], r["cost"] is None, r["cost"], r["id"]),
    )


def recommend(rows, task, minimum=0):
    candidates = rank(rows, True, task, minimum)
    if not candidates or task not in TASKS:
        return None
    first = candidates[0]
    result = {
        "best": first,
        "reason": f"{task} · ελάχιστη γνωστή τιμή · {first['unit']}",
    }
    if task == "chat" and first["mmlu"] is not None:
        for other in candidates[1:]:
            if (
                other["unit"] == first["unit"]
                and other["mmlu"] is not None
                and other["mmlu"] > first["mmlu"]
            ):
                result.update(
                    better=other,
                    gain=other["mmlu"] - first["mmlu"],
                    extra=other["cost"] - first["cost"],
                )
                break
    return result


def config(row):
    if not row["mode"]:
        raise ValueError("Μη επιβεβαιωμένο μοντέλο")
    return yaml.safe_dump(
        {
            "model_list": [
                {
                    "model_name": "deepinfra-" + row["id"],
                    "litellm_params": {
                        "model": "openai/" + row["id"],
                        "api_base": "https://api.deepinfra.com/v1/openai",
                        "api_key": "os.environ/DEEPINFRA_API_KEY",
                    },
                    "model_info": {"mode": row["mode"]},
                }
            ]
        },
        sort_keys=False,
    )
