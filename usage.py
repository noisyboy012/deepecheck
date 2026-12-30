from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal


def price(incoming, outgoing, a, b):
    if a is None or b is None:
        return None
    return (incoming * Decimal(str(a)) + outgoing * Decimal(str(b))) / 1000000


KNOWN = frozenset(
    (
        "openai",
        "anthropic",
        "azure",
        "azure_ai",
        "bedrock",
        "vertex_ai",
        "gemini",
        "google",
        "deepinfra",
        "local",
        "ollama",
        "ollama_chat",
        "vllm",
        "hosted_vllm",
        "groq",
        "openrouter",
        "mistral",
        "deepseek",
        "cohere",
        "xai",
        "together_ai",
        "huggingface",
        "fireworks_ai",
        "perplexity",
        "cerebras",
        "sambanova",
        "voyage",
        "replicate",
        "cloudflare",
        "github_copilot",
    )
)


def metrics(rows):
    def total(key):
        values = [r[key] for r in rows]
        return None if None in values else sum(values)

    samples = total("samples")
    return {
        "requests": total("requests"),
        "failed": total("failed"),
        "incoming": total("incoming"),
        "outgoing": total("outgoing"),
        "spend": total("spend"),
        "last": max((r["last"] for r in rows), default=None),
        "latency": sum(r["ms"] or 0 for r in rows) / samples if samples else None,
    }


def report(snapshot, days, now, catalog):
    today = datetime.fromtimestamp(now, UTC).date()
    daily = {(today - timedelta(days=i)).isoformat(): [] for i in reversed(range(days))}
    monthly = {day[:7]: [] for day in daily}
    configured = {m["id"]: m for m in snapshot["inventory"]}
    fields = ("alias", "provider", "mode", "upstream", "input", "output")
    models = {
        k: {**{field: m[field] for field in fields}, "installed": True}
        for k, m in configured.items()
    }
    known = KNOWN | {m["provider"] for m in configured.values()}
    groups = defaultdict(list)
    providers = defaultdict(list)
    selected = []
    for row in snapshot["rows"]:
        day = row["day"]
        if day not in daily:
            continue
        model = configured.get(row["id"])
        if model:
            key = model["id"]
        else:
            provider = row["provider"] if row["provider"] in known else "unknown"
            key = (provider,)
            models[key] = {
                "installed": False,
                "alias": "Ανώνυμο ιστορικό",
                "provider": provider,
                "upstream": "",
                "mode": "",
                "input": None,
                "output": None,
            }
        groups[key].append(row)
        providers[models[key]["provider"]].append(row)
        daily[day].append(row)
        monthly[day[:7]].append(row)
        selected.append(row)
    generated = snapshot["generated"]
    stale = not 0 <= now - generated <= 900
    savings = []
    lookup = {r["id"]: r for r in catalog}
    for idx, (key, m) in enumerate(models.items()):
        m.update(metrics(groups[key]))
        m["projection"] = m["spend"] * 30 / days if m["spend"] is not None else None
        source = (
            lookup.get(m["upstream"])
            if m["provider"] == "deepinfra" and m["installed"]
            else None
        )
        if not source:
            continue
        m["mode"] = m["mode"] or source["mode"]
        for field in ("input", "output"):
            m["list_" + field] = source[field]
            if m[field] is not None and source[field] is not None:
                m["delta_" + field] = Decimal(str(m[field])) - source[field]
        if (
            stale
            or m["mode"] != "chat"
            or None in (m["incoming"], m["outgoing"])
            or not (m["incoming"] + m["outgoing"])
        ):
            continue

        def quote(r, m=m):
            if (
                r["active"]
                and r["mode"] == "chat"
                and r["unit"] == "1M tokens"
                and not r["special"]
                and r["tokens"]
                and r["tokens"] > 0
            ):
                return price(m["incoming"], m["outgoing"], r["input"], r["output"])

        base = quote(source)
        if base is None:
            continue
        for target in catalog:
            cost = quote(target)
            if (
                cost is not None
                and source["id"] != target["id"]
                and source["category"] == target["category"]
                and set(source["caps"]) <= set(target["caps"])
                and source["tokens"] <= target["tokens"]
            ):
                savings.append(
                    {
                        "index": idx,
                        "target": target["id"],
                        "base": base,
                        "cost": cost,
                        "difference": base - cost,
                    }
                )

    def summarize(series):
        return {key: metrics(rows) for key, rows in series.items()}

    return {
        "generated": generated,
        "stale": stale,
        "savings": savings,
        "total": metrics(selected),
        "daily": summarize(daily),
        "monthly": summarize(monthly),
        "providers": summarize(providers),
        "models": list(models.values()),
    }
