import json
import os
import time
from datetime import UTC, datetime

import pytest
from playwright.sync_api import expect, sync_playwright
from test_usage import deployment, sample
from test_web import service  # noqa: F401

from ops.export_usage import route


@pytest.mark.usefixtures("service")
def test_dashboard(request, tmp_path, monkeypatch):
    url, (user, password), _ = request.getfixturevalue("service")
    path = tmp_path / "usage.json"
    monkeypatch.setenv("USAGE_PATH", str(path))
    path.write_text(
        json.dumps(
            {
                "generated": time.time(),
                "inventory": [route(deployment(1)) | {"upstream": "beta"}],
                "rows": [sample(datetime.now(UTC).date().isoformat())],
            }
        )
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge" if os.name == "nt" else None)
        page = browser.new_page(
            http_credentials={"username": user, "password": password},
            viewport={"width": 375, "height": 810},
        )
        page.set_default_timeout(3000)
        page.goto(url)
        for tab in ["Επισκόπηση", "Τα μοντέλα μου", "Εξερεύνηση", "Εξοικονόμηση"]:
            page.get_by_role("button", name=tab, exact=True).click()
            if tab == "Επισκόπηση":
                expect(page.locator("#overview")).to_contain_text("1,25 USD")
                page.select_option("#days", "7")
                expect(page.locator("#daily rect")).to_have_count(7)
            if tab == "Τα μοντέλα μου":
                page.select_option("#provider", "deepinfra")
                expect(page.locator("#mine")).to_contain_text("shared")
            if tab == "Εξερεύνηση":
                expect(page.locator("#caps input[value=json]")).to_have_count(1)
                expect(page.locator("#caps input[value=structured]")).to_have_count(1)
                page.select_option("#category", "Γλώσσα")
                page.select_option("#publisher", "DeepInfra")
                page.select_option("#installed", "yes")
                expect(page.locator("tbody tr")).to_have_count(1)
                expect(page.locator("tbody")).to_contain_text("beta")
            assert page.evaluate("document.documentElement.scrollWidth<=375")
        page.get_by_role("button", name="Επισκόπηση", exact=True).click()
        chart = page.evaluate(
            "() => chart('probe','USD',{a:{spend:null,requests:1},b:{spend:0,requests:1}}).outerHTML"
        )
        assert "Άγνωστο" in chart and "0 USD" in chart and chart.count("<rect") == 1
        assert "Μέγιστο · Άγνωστο" in page.evaluate(
            "() => chart('probe','USD',{a:{spend:null,requests:1}}).textContent"
        )
        browser.close()
