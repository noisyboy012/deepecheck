import asyncio
import secrets
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_catalog import raw

from monitor import Monitor


@pytest.fixture
def service(tmp_path):
    from app import create

    password, token = secrets.token_hex(), secrets.token_hex()
    m = Monitor(tmp_path / "db", lambda: [raw("<b>alpha</b>"), raw("beta")])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(create(m, password, token), log_level="error", ws="none")
        )
        t = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        t.start()
        try:
            for _ in range(200):
                if server.started and m.state()["last"]:
                    break
                time.sleep(0.05)
            assert m.state()["last"]
            yield url, ("admin", password), token
        finally:
            server.should_exit = True
            t.join(10)


def test_auth(service):
    url, auth, _ = service
    with httpx.Client(base_url=url) as c:
        anonymous = c.get("/api/state")
        assert anonymous.status_code == 401
        assert (
            c.get("/health").is_success and c.post("/mcp", auth=auth).status_code == 401
        )
        assert c.post("/api/refresh", auth=auth).status_code == 403
        csrf = c.get("/api/state", auth=auth).json()["csrf"]
        assert c.post(
            "/api/settings",
            json={"mix": 45, "minutes": 5},
            headers={"X-CSRF": csrf},
            auth=auth,
        ).is_success
        assert c.get("/api/state", auth=auth).json()["mix"] == 45


def test_sdk(service):
    url, _, token = service

    async def exercise():
        async with (
            httpx.AsyncClient(headers={"Authorization": "Bearer " + token}) as client,
            streamable_http_client(url + "/mcp", http_client=client) as (r, w, _),
            ClientSession(r, w) as s,
        ):
            await s.initialize()
            tools = await s.list_tools()
            assert len(tools.tools) == 7
            for t in tools.tools:
                args = {
                    "compare_models": {"ids": ["beta"]},
                    "generate_litellm_config": {"model": "beta"},
                    "recommend_models": {"task": "chat"},
                }.get(t.name, {})
                result = await s.call_tool(t.name, args)
                assert not result.isError and result.structuredContent["last"]

    asyncio.run(exercise())


def test_ui(service):
    import os

    from playwright.sync_api import sync_playwright

    url, (user, password), _ = service
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge" if os.name == "nt" else None)
        page = b.new_page(
            http_credentials={"username": user, "password": password},
            permissions=["clipboard-read", "clipboard-write"],
        )
        page.set_default_timeout(4000)
        assert page.goto(url).ok
        page.fill("#query", "alpha")
        assert (
            "<b>alpha</b>" in page.inner_text("tbody")
            and not page.locator("tbody b").count()
        )
        page.get_by_text("ID", exact=True).first.click()
        assert page.evaluate("navigator.clipboard.readText()") == "<b>alpha</b>"
        page.check("tbody input")
        page.click("#compare")
        assert "alpha" in page.inner_text("dialog[open]")
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 390, "height": 830})
        assert page.evaluate("document.documentElement.scrollWidth<=390")
        page.click("#log")
        page.wait_for_selector("dialog[open]")
        b.close()
