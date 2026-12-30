"""Host only. Never log upstream payloads or exceptions."""

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


def label(value):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[\w.+-][\w.:+ ()/\[\]-]{0,199}", value)
        and not re.search(r"//|\bsk-|\bsecret\b|\bbearer\b", value, re.IGNORECASE)
    ):
        return value
    return ""


def route(item):
    p, info = item["litellm_params"], item["model_info"]
    model = label(p.get("model"))
    prefix, sep, name = model.partition("/")
    wrapper = label(
        p.get("custom_llm_provider")
        or info.get("litellm_provider")
        or (prefix if sep else "")
    ).lower()
    host = urlsplit(p.get("api_base") or p.get("base_url") or "").hostname
    provider = (
        "deepinfra"
        if host and (host == "deepinfra.com" or host.endswith(".deepinfra.com"))
        else wrapper
    )

    def rate(key):
        value = p.get(key)
        if value is None:
            value = info.get(key)
        return (
            float(value) * 1000000 if value is not None and float(value) >= 0 else None
        )

    return {
        "input": rate("input_cost_per_token"),
        "output": rate("output_cost_per_token"),
        "id": info["id"],
        "alias": label(item["model_name"]),
        "provider": provider or "unknown",
        "wrapper": wrapper,
        "upstream": name if sep and prefix.lower() == wrapper else model,
        "mode": label(info.get("mode")),
    }


def inventory(fetch):
    rows = []
    ids = set()
    n = 1
    while True:
        page = fetch(n)
        if n == 1:
            total = page["total_count"]
            pages = (total + 99) // 100
        if (
            page["current_page"],
            page["total_count"],
            page["total_pages"],
            page["size"],
        ) != (n, total, pages, 100) or len(page["data"]) != min(100, total - len(rows)):
            raise ValueError("pagination")
        for item in page["data"]:
            row = route(item)
            if not row["id"] or row["id"] in ids:
                raise ValueError("identity")
            ids.add(row["id"])
            rows.append(row)
        if n >= pages:
            return rows
        n += 1


CALLS = [
    "completion",
    "text_completion",
    "responses",
    "embedding",
    "image_generation",
    "image_edit",
    "create_video",
    "video_generation",
    "audio",
    "audio_transcription",
    "audio_speech",
    "transcription",
    "speech",
    "rerank",
    "moderation",
    "messages",
    "anthropic_messages",
    "generate_content",
]
PREDICATE = (
    "call_type IN ("
    + ",".join(repr(prefix + c) for c in CALLS for prefix in ("", "a"))
    + ")"
)
SQL = rf"""
\set ON_ERROR_STOP on
\set QUIET on
BEGIN READ ONLY;
SET LOCAL statement_timeout='30s';
SET LOCAL TIME ZONE 'UTC';
SELECT coalesce(json_agg(g),'[]') FROM (
 SELECT "startTime"::date AS day, model_id AS id, model_group AS alias, model AS upstream, custom_llm_provider AS provider,
 count(*) AS requests,count(*) FILTER (WHERE lower(status) IN ('failure','failed','error')) AS failed,
 CASE WHEN count(prompt_tokens)=count(*) THEN sum(prompt_tokens) END AS incoming,
 CASE WHEN count(completion_tokens)=count(*) THEN sum(completion_tokens) END AS outgoing,
 CASE WHEN count(spend)=count(*) THEN sum(spend) END AS spend,
 sum(request_duration_ms) AS ms,count(request_duration_ms) AS samples,max("startTime") AS last
 FROM "LiteLLM_SpendLogs"
 WHERE "startTime">=CURRENT_DATE-89 AND "startTime"<=LOCALTIMESTAMP AND {PREDICATE}
 GROUP BY 1,2,3,4,5
) g;
COMMIT;
"""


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


def match(row, configured):
    if row["id"]:
        return configured.get(row["id"])

    def agrees(m):
        names = {
            m["upstream"],
            m["wrapper"] + "/" + m["upstream"],
            m["provider"] + "/" + m["upstream"],
        }
        return (
            (not row["provider"] or row["provider"] in (m["provider"], m["wrapper"]))
            and (not row["alias"] or row["alias"] == m["alias"])
            and (not row["upstream"] or row["upstream"] in names)
        )

    candidates = [m for m in configured.values() if agrees(m)]
    if len(candidates) == 1 and (row["alias"] or row["upstream"]):
        return candidates[0]


def aggregates(configured):
    known = KNOWN | {m["provider"] for m in configured.values()}

    result = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'psql -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
        ],
        cwd="/opt/litellm",
        input=SQL,
        text=True,
        encoding="utf8",
        capture_output=True,
        check=True,
        timeout=50,
    )
    for group in json.loads(result.stdout):
        # Match exact, unmodified SQL dimensions in memory only. A present
        # deployment ID that fails lookup never becomes an alias lookup.
        model = match(group, configured)
        provider = (group["provider"] or "").lower()
        row = {
            "id": model["ref"] if model else "",
            "provider": model["provider"]
            if model
            else provider
            if provider in known
            else "unknown",
        }
        for k in (
            "requests",
            "failed",
            "incoming",
            "outgoing",
            "samples",
            "ms",
            "spend",
        ):
            value = group[k]
            if value is not None and type(value) not in (int, float):
                raise ValueError(k)
            row[k] = value
        for k in ("last", "day"):
            if not re.fullmatch("[0-9T:.-]+", group[k]):
                raise ValueError(k)
            row[k] = group[k]
        yield row


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(n):
    with open("/opt/litellm/.env", encoding="utf8") as stream:
        key = next(
            line.partition("=")[2].strip().strip("'\"")
            for line in stream
            if line.partition("=")[0].strip() == "LITELLM_MASTER_KEY"
        )
    request = Request(
        f"http://localhost:4000/v2/model/info?page={n}&size=100",
        headers={"Authorization": "Bearer " + key},
    )
    with build_opener(ProxyHandler({}), NoRedirect()).open(
        request, timeout=10
    ) as response:
        return json.load(response)


def export(path, fetch_page=fetch):
    configured = {
        m["id"]: {**m, "ref": f"route-{i}"} for i, m in enumerate(inventory(fetch_page))
    }
    snapshot = {
        "generated": int(time.time()),
        "inventory": [
            {
                **{k: v for k, v in m.items() if k not in ("id", "ref", "wrapper")},
                "id": m["ref"],
            }
            for m in configured.values()
        ],
        "rows": list(aggregates(configured)),
    }
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as file:
        tmp = Path(file.name)
    try:
        tmp.write_text(json.dumps(snapshot, allow_nan=False), encoding="utf8")
        if os.name == "posix":
            os.chown(tmp, -1, 10001)
        tmp.chmod(0o640)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        export(Path("/opt/deepecheck/reports/usage.json"))
    except Exception:  # noqa: BLE001 - never expose upstream errors
        raise SystemExit("Usage export failed") from None
