"""Host only. Never log upstream payloads or exceptions."""

import json
import os
import re
import stat
import subprocess
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


def label(value):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[\w.+*-][\w.:+ ()/\[\]*-]{0,199}", value)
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


def aggregates(configured, visible):
    known = KNOWN | {m["provider"] for m in visible.values()}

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
            "provider": visible[model["ref"]]["provider"]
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


FIELDS = ("alias", "provider", "upstream", "mode")


def approvals(path=Path("/opt/deepecheck/approved-models.json")):
    try:
        flags = (
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK
            if os.name == "posix"
            else os.O_RDONLY
        )
        with os.fdopen(os.open(path, flags), "r", encoding="utf8") as stream:
            meta = os.fstat(stream.fileno())
            if (
                meta.st_uid != 0
                or not stat.S_ISREG(meta.st_mode)
                or stat.S_IMODE(meta.st_mode) not in (0o600, 0o400)
            ):
                return set()
            entries = json.load(stream)
        if not isinstance(entries, list) or not all(
            isinstance(entry, list)
            and len(entry) == 4
            and all(isinstance(v, str) for v in entry)
            for entry in entries
        ):
            return set()
        return {tuple(entry) for entry in entries}
    except (OSError, ValueError, RecursionError):
        return set()


def public_approvals():
    # Fetch the entire public list, never send inventory or authorization.
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            "https://api.deepinfra.com/models/list", timeout=10
        ) as response:
            catalog = json.load(response)
        result = set()
        for row in catalog:
            name = row["model_name"]
            if not isinstance(name, str) or "*" in name:
                continue
            result.add((name, "deepinfra", name, ""))
            tags = row.get("tags") or []
            if isinstance(tags, list) and "openai" in tags:
                if row.get("type") == "text-generation" and "completion" not in tags:
                    result.add((name, "deepinfra", name, "chat"))
                elif row.get("type") == "embeddings":
                    result.add((name, "deepinfra", name, "embedding"))
        return result
    except (HTTPException, OSError, ValueError, KeyError, TypeError, RecursionError):
        return set()


def display(m, index, approved):
    labels = tuple(m[k] for k in FIELDS)
    if not m["alias"] or labels not in approved:
        labels = (f"Μοντέλο {index}", "unknown", "", "")
    return {
        "id": m["ref"],
        "input": m["input"],
        "output": m["output"],
        **dict(zip(FIELDS, labels, strict=True)),
    }


def export(path, fetch_page=fetch):
    configured = {
        m["id"]: {**m, "ref": f"route-{i}"} for i, m in enumerate(inventory(fetch_page))
    }
    approved = approvals()
    if any(
        m["provider"] == "deepinfra"
        and m["alias"]
        and m["alias"] == m["upstream"]
        and tuple(m[k] for k in FIELDS) not in approved
        for m in configured.values()
    ):
        approved.update(public_approvals())
    visible = {
        m["ref"]: display(m, i, approved) for i, m in enumerate(configured.values(), 1)
    }
    snapshot = {
        "generated": int(time.time()),
        "inventory": list(visible.values()),
        "rows": list(aggregates(configured, visible)),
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
