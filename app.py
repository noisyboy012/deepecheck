import asyncio
import base64
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from catalog import TASKS, config, picks, rank, recommend
from monitor import LABELS, Monitor, dump, webhook


class Settings(BaseModel):
    mix: int = Field(strict=True, ge=0, le=100)
    minutes: int = Field(strict=True, ge=5, le=5256000)


def clock():
    return int(time.time())


def create(m=None, password=None, token=None):
    csrf = secrets.token_hex(32)
    sdk = FastMCP(
        "DeepECheck",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
    )

    def answer(s, data):
        return json.loads(
            dump(
                {"last": s["last"], "stale": s["stale"], "mix": s["mix"], "data": data}
            )
        )

    def bound(n):
        return max(1, min(n, 100))

    @sdk.tool()
    def list_models(
        query: str = "",
        kind: str = "",
        task: str = "",
        minimum: int = 0,
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, object]:
        s = m.state(clock())
        rows = [
            r
            for r in rank(s["models"], False, task, minimum, kind)
            if query.casefold() in r["id"].casefold()
        ]
        start = max(0, offset)
        return answer(s, rows[start : start + bound(limit)])

    @sdk.tool()
    def cheapest_models(
        kind: str = "text-generation", task: str = "", minimum: int = 0, limit: int = 10
    ) -> dict[str, object]:
        s = m.state(clock())
        return answer(s, rank(s["models"], True, task, minimum, kind)[: bound(limit)])

    @sdk.tool()
    def compare_models(ids: list[str]) -> dict[str, object]:
        s = m.state(clock())
        return answer(s, [r for r in s["models"] if r["id"] in ids[:10]])

    @sdk.tool()
    def price_history(
        model: str = "", limit: int = 25, offset: int = 0
    ) -> dict[str, object]:
        return answer(
            m.state(clock()), m.history(model, bound(limit), max(offset, 0), True)
        )

    @sdk.tool()
    def recommend_models(task: str, minimum: int = 0) -> dict[str, object]:
        s = m.state(clock())
        return answer(s, recommend(s["models"], task, minimum))

    @sdk.tool()
    def get_withdrawn_models(limit: int = 50, offset: int = 0) -> dict[str, object]:
        s = m.state(clock())
        rows = [
            {"id": k, "status": "pending" if v else "absent"}
            for k, v in s["missing"].items()
        ] + [r for r in s["models"] if not r["active"]]
        start = max(offset, 0)
        return answer(s, rows[start : start + bound(limit)])

    @sdk.tool()
    def generate_litellm_config(model: str) -> dict[str, object]:
        s = m.state(clock())
        row = next((r for r in s["models"] if r["id"] == model), None)
        return answer(s, config(row) if row else None)

    transport = sdk.streamable_http_app()

    async def schedule():
        while True:
            try:
                await asyncio.to_thread(m.tick, clock())
            except Exception:
                logging.getLogger(__name__).exception("Scheduler tick failed")
            await asyncio.sleep(2)

    @asynccontextmanager
    async def lifespan(app):
        nonlocal m, password, token
        password = password or os.environ["WEB_PASSWORD"]
        token = token or os.environ["MCP_TOKEN"]
        if not password or not token or token == password:
            raise ValueError("Distinct credentials required")
        m = m or Monitor(
            os.getenv("DB_PATH", "/data/catalog.db"),
            send=webhook(os.getenv("HERMES_URL"), os.getenv("HERMES_SECRET")),
        )
        async with sdk.session_manager.run():
            job = asyncio.create_task(schedule())
            try:
                yield
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @api.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path != "/health":
            is_sdk = path == "/mcp"
            scheme = "Bearer" if is_sdk else "Basic"
            credential = (
                token
                if is_sdk
                else base64.b64encode(("admin:" + password).encode()).decode()
            )
            if not secrets.compare_digest(
                request.headers.get("authorization", "").encode(),
                f"{scheme} {credential}".encode(),
            ):
                return Response(
                    status_code=401,
                    headers={"WWW-Authenticate": scheme + ' realm="DeepECheck"'},
                )
            if (
                not is_sdk
                and request.method != "GET"
                and request.headers.get("x-csrf") != csrf
            ):
                return Response(status_code=403)
        result = await call_next(request)
        result.headers["Cache-Control"] = "no-store"
        result.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return result

    @api.get("/health")
    def health():
        return {"ok": True}

    @api.get("/")
    def home():
        return FileResponse("static/index.html")

    @api.get("/api/state")
    def state():
        s = m.state(clock())
        s.update(csrf=csrf, labels=LABELS, tasks=TASKS, picks=picks(s["models"]))
        for row in s["models"]:
            if row["mode"]:
                row["yaml"] = config(row)
        return Response(dump(s), media_type="application/json")

    @api.get("/api/usage")
    def usage(days: int = 30):
        from usage import report

        if days not in (7, 30, 90):
            raise HTTPException(422, "7, 30 ή 90")
        now = clock()
        s = m.state(now)
        try:
            with open(
                os.getenv("USAGE_PATH", "/reports/usage.json"), encoding="utf8"
            ) as stream:
                result = report(
                    json.load(stream), days, now, [] if s["stale"] else s["models"]
                )
            return Response(dump(result), media_type="application/json")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"stale": True, "generated": None, "models": [], "savings": []}

    @api.get("/api/history")
    def history(model: str = "", offset: int = 0):
        return m.history(model, 100, max(offset, 0))

    @api.get("/api/recommend")
    def suggest(task: str, minimum: int = 0):
        return recommend_models(task, minimum)

    @api.post("/api/settings")
    def update(data: Settings):
        m.settings(data.mix, data.minutes, clock())
        return True

    @api.post("/api/refresh")
    def refresh():
        m.tick(clock(), True)
        return True

    @api.post("/api/accept")
    def accept(key: str):
        try:
            m.accept(key, clock())
        except ValueError:
            raise HTTPException(409, "Expired review")
        return True

    api.mount("/static", StaticFiles(directory="static", check_dir=False))
    api.mount("/", transport)
    return api


app = create()
