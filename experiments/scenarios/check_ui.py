"""Optional browser smoke test. Uses Playwright with an installed Chrome or Chromium."""

import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from src.demo import audit
from src.server import Workbench

from .check_stage import check_stage


def check(page, origin, width):
    def exported(selector):
        with page.expect_download() as download:
            page.locator(selector).first.click()
        bundle = json.loads(download.value.path().read_bytes())
        assert audit(bundle) == bundle["head"]
        return bundle

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.url

    page.set_viewport_size({"width": width, "height": 900})
    page.goto(origin)
    expect(page.locator("#pair .policy-card")).to_have_count(2)
    expect(page.locator("#map .delta")).to_have_count(18)
    fits()
    assert len(exported("#report")["changed"]) == 18
    assert len(exported("#pair article:last-child .flex button:last-child")["payments"]) == 1
    page.locator("#next").click()
    expect(page.locator("#west")).to_have_value("65")
    page.locator("#east").fill("49.99")
    page.locator("#run-pair").click()
    expect(page.locator("#pair .allow")).to_have_count(4)
    for preset, text in [("equivalent", "Same cap"), ("expiry", "299s"), ("cap", "$500.00")]:
        page.locator(f'[data-preset="{preset}"]').click()
        expect(page.locator("#probes")).to_contain_text(text)
        expect(page.locator("#map .delta")).to_have_count(0)
        fits()
    page.locator('[data-preset="conflict"]').click()
    expect(page.locator("#compare-status")).to_contain_text("$600.01")
    expect(page.locator("#comparison")).to_be_hidden()
    draft = page.locator("#after")
    draft.fill(draft.input_value().replace("$600.00", "$100.01"))
    page.locator("#compare").click()
    expect(page.locator("#probes")).to_contain_text("$100.01")
    fits()

    # Both the cap and review text changed. Only REVIEW explains this pair.
    page.locator('[data-preset="equality"]').click()
    expect(page.locator("#map .delta")).to_have_count(18)
    page.locator("#edit").click()
    draft.fill(draft.input_value().replace("$500.00", "$505.00"))
    page.locator("#compare").click()
    expect(page.locator("#probes")).to_contain_text("$500.01")
    expect(page.locator("#pair .predicate")).to_have_text(
        ["Line 2 · Auto ≤ 11500¢ · TTL 300s", "Line 2 · Auto < 11500¢ · TTL 300s"]
    )

    page.locator('#modes a[href="#review"]').click()
    for title in ["Approve $55", "Approved.", "Both legs", "No second payment"]:
        expect(page.locator("#review-title")).to_contain_text(title)
        fits()
        if title != "No second payment":
            page.locator("#actions button").first.click()
    assert exported("#save-review")["events"][-1]["failed"] == ["DUPLICATE"]
    page.locator("#restart").click()
    page.locator("#actions button").first.click()
    page.get_by_role("button", name="At 300s").click()
    expect(page.locator("#review-title")).to_contain_text("expired")
    page.locator('[data-case="cap"]').click()
    page.locator("#actions button").first.click()
    page.locator("#actions button").first.click()
    expect(page.locator("#ledger-value")).to_have_text("$25.00")
    page.locator('[data-case="race"]').click()
    expect(page.locator("#review-title")).to_contain_text("One hold")
    assert len(exported("#save-review")["payments"]) == 1

    page.locator('#modes a[href="#storm"]').click()
    for case, count in [("storm", 2), ("route", 1), ("cap", 1), ("claim", 1), ("entitlement", 2)]:
        if case != "storm":
            page.locator(f'#cases a[href="#{case}"]').click()
        expect(page.locator("#events details").first).to_be_visible()
        expect(page.locator("#export")).to_be_enabled()
        data = exported("#export")
        assert len(data["payments"]) == count
        if case == "entitlement":
            assert data["events"][0]["failed"] == ["ENTITLEMENT"]
            expect(page.locator("#diff")).to_be_hidden()
        else:
            assert data.get("case", "storm") == case
        fits()
    page.locator('#cases a[href="#storm"]').click()
    expect(page.locator("#export")).to_be_enabled()
    cap = page.locator("#lines textarea").first
    cap.fill(cap.input_value().replace("$500.00", "$110.00"))
    page.locator("#compile").click()
    expect(page.locator("#jump")).to_contain_text("#02 · Denied (CAP + REVIEW)")
    fits()
    print(f"PASS at {width}px · comparisons, operator steps, race and all five case files")


def main():
    executable = os.environ.get("CHROME_BIN")
    options = {"executable_path": executable} if executable else {"channel": "chrome"}
    with sync_playwright() as runtime, ThreadingHTTPServer(("127.0.0.1", 0), Workbench) as lab:
        thread = Thread(target=lab.serve_forever, daemon=True)
        thread.start()
        browser = runtime.chromium.launch(**options)
        errors = []
        origin = f"http://127.0.0.1:{lab.server_port}"
        replay = Path(__file__).resolve().parents[2] / "demo/stage/Play-Offline.html"
        try:
            for width in (1280, 390):
                page = browser.new_page()
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                check(page, origin, width)
                page.close()
            receipts = []
            for url in (origin + "/stage", replay.as_uri()):
                page = browser.new_page(viewport={"width": 1280, "height": 720})
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                receipts.append(check_stage(page, url))
                page.close()
            assert receipts[0] == receipts[1], "Recorded stage evidence differs from live runs"
            assert not errors, errors
        finally:
            browser.close()
            lab.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
