import json
import os
import time
from datetime import UTC, datetime

import pytest
from playwright.sync_api import expect, sync_playwright
from test_usage import deployment, sample
from test_web import service  # noqa: F401

from ops.export_usage import route


@pytest.fixture
def dashboard(request, tmp_path, monkeypatch):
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
        page.wait_for_selector("#daily", state="attached")
        yield page
        browser.close()


def test_dashboard(dashboard):
    page = dashboard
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
            page.click("#more")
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


def test_explorer(dashboard):
    page = dashboard
    assert page.is_hidden("#publisher")
    page.press("#more", "Enter")
    page.fill("#ceiling", "0")
    page.click("#more")
    expect(page.locator("#more")).to_contain_text("1")
    page.click("#reset")
    assert page.input_value("#ceiling") == ""
    page.locator("tbody input").first.check()
    expect(page.locator("#compare")).to_contain_text("1")
    page.click("#clearSelection")
    expect(page.locator("tbody input:checked")).to_have_count(0)
    page.select_option("#theme", "dark")
    page.reload()
    expect(page.locator("html")).to_have_css("color-scheme", "dark")


def test_route_details(dashboard):
    page = dashboard
    page.set_viewport_size({"width": 1360, "height": 900})
    page.click('[data-page="mine"]')
    row = page.locator("#routes summary").first
    expect(row).to_be_visible()
    assert row.bounding_box()["height"] < 100
    row.press("Enter")
    expect(page.locator("#routes details[open]")).to_contain_text("διάρκεια")
    page.set_viewport_size({"width": 375, "height": 810})
    assert page.evaluate("document.documentElement.scrollWidth<=375")


def test_spend(dashboard):
    page = dashboard
    page.click('[data-page="overview"]')
    assert page.locator("#daily text").count() >= 3
    page.evaluate("""() => {
        usage.providers = {a:{spend:null}, b:{spend:0}, c:{spend:1}};
        overview();
    }""")
    assert page.locator("#overview ol li").all_inner_texts()[0].startswith("c")


def test_comparison(dashboard):
    page = dashboard
    page.click('[data-page="saving"]')
    page.evaluate("""() => {
        usage.savings = [
          {index:0,target:'a',base:'0.000002',cost:'0.000001',difference:'0.000001'},
          {index:0,target:'b',base:0,cost:1,difference:-1}
        ];
        saving();
    }""")
    result = page.locator("#saving")
    expect(result).to_contain_text("50%")
    expect(result).to_contain_text("0,000001 USD")
    assert result.locator("progress").last.evaluate("e => e.position") == 0.5
    result.locator("select").last.select_option("b")
    expect(result).not_to_contain_text("%")
    expect(result).to_contain_text("-1 USD")
