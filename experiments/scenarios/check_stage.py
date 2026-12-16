"""Run the same 14 cues against the live lab and the portable offline show."""

import json
from itertools import product

from playwright.sync_api import Page, expect

from src.demo import audit


def amounts(bundle):
    return [payment["amount_cents"] for payment in bundle["payments"]]


def check_stage(page: Page, url: str) -> dict:
    offline = url.startswith("file:")
    page.context.set_offline(offline)
    page.goto(url)
    mode = "Recorded replay" if offline else "Live simulation"
    expect(page.locator("#mode")).to_have_text(mode)
    press = page.keyboard.press
    receipts = {}

    def cue(number, key="ArrowRight"):
        if key:
            press(key)
        expect(page.locator("#cue")).to_have_text(f"{number:02} / 14", timeout=12_000)
        if number in (1, 11, 14):
            expect(page.locator("#scene img")).not_to_have_js_property("naturalWidth", 0)
        if 4 <= number <= 7:
            expect(page.locator(".entry")).to_have_count(number - 2)
            expect(page.locator(".balance b")).to_have_text("$60" if number < 6 else "$115")

    def evidence(number):
        expect(page.locator("#evidence")).to_be_visible()
        press("i")
        with page.expect_download() as download:
            page.locator("#download").click()
        bundle = json.loads(download.value.path().read_bytes())
        receipts[number] = audit(bundle)
        assert receipts[number] == bundle["head"]
        expect(page.locator("#panel .mono")).to_have_text(bundle["head"])
        press("Escape")
        expect(page.locator("#panel")).to_be_hidden()
        return bundle

    cue(1, None)
    cue(1, "j")
    cue(2)
    expect(page.locator("#scene h1")).to_have_text("$115")
    cue(3)
    expect(page.locator(".code code")).to_contain_text(["10000", "300s"])
    preview = evidence(3)
    cue(4)
    expect(page.locator("#hold")).to_be_visible()
    expect(page.locator("#next")).to_be_hidden()
    page.locator("#help").click()
    test = page.locator("#test")
    prompt = test.inner_text()
    press("j")
    expect(test).not_to_have_text(prompt)
    page.locator("#close").click()
    cue(4)
    expect(page.locator("#notice")).not_to_be_empty()
    cue(4, "n")
    expect(page.locator("#hold")).to_be_hidden()
    expect(page.locator("#approve")).to_be_visible()
    held = evidence(4)
    assert held == preview
    assert amounts(held) == [6000] and held["events"][-1]["failed"] == ["REVIEW"]

    # A USB button emits physical J even when the active keyboard layout is Hebrew.
    page.locator("body").dispatch_event("keydown", {"key": "ח", "code": "KeyJ"})
    cue(5, None)
    approved = evidence(5)
    assert approved["events"][-1]["ref"] == held["head"]
    assert approved["events"][-1]["decision"] == "approve" and amounts(approved) == [6000]
    cue(6)
    retry = evidence(6)
    assert retry["events"][-1]["approval_age"] == 30 and amounts(retry) == [6000, 5500]
    cue(7)
    duplicate = evidence(7)
    assert duplicate["events"][-1]["failed"] == ["DUPLICATE"]
    assert duplicate["payments"] == retry["payments"]

    cue(8)
    expect(page.locator(".votes button")).to_have_count(2)
    cue(9, "b")
    expect(page.locator(".mapScene small")).to_contain_text("B")
    expect(page.locator("#cells button")).to_have_count(400)
    expect(page.locator("#cells .changed")).to_have_count(18)
    expect(page.locator("#pair")).to_have_text("$60 + $55 = $115")
    expect(page.locator("#sides .good")).to_have_count(1)
    expect(page.locator("#sides .wait")).to_contain_text("$55")
    comparison = evidence(9)
    grid = list(range(500, 10001, 500))
    assert comparison["grid"] == grid
    pairs = product(grid, repeat=2)
    assert comparison["changed"] == [
        i for i, (west, east) in enumerate(pairs) if west + east == 11500
    ]
    page.locator('#cells [data-i="0"]').click()
    expect(page.locator("#sides .good")).to_have_count(2)
    page.locator('#cells [data-i="399"]').click()
    expect(page.locator("#sides .wait")).to_have_count(2)

    cue(10)
    expect(page.locator("article code")).to_have_text(["299 < 300 seconds", "299 ≥ 299 seconds"])
    expiry = evidence(10)
    assert not expiry["changed"]
    probe = next(p for p in expiry["probes"] if p["rule"] == "EXPIRY")
    assert probe["age"] == 299 and [amounts(b) for b in probe["evidence"]] == [[10001], []]
    cue(11)
    expect(page.locator(".credit strong")).to_contain_text("$40")
    claim = evidence(11)
    assert claim["case"] == "claim" and amounts(claim) == [4000]
    cue(12)
    expect(page.locator("article .bad")).to_contain_text("$40")
    expect(page.locator("article .good")).to_contain_text("$115")
    entitled = evidence(12)
    denied = entitled["events"][0]
    assert denied["failed"] == ["ENTITLEMENT"] and denied["remaining_cents"] == 0
    assert amounts(entitled) == [6000, 5500]
    cue(13)
    expect(page.locator(".numbers b")).to_have_count(3)
    cue(14)
    assert evidence(14) == duplicate

    page.locator("#next").click()
    page.locator("#confirm").click()
    cue(1, None)
    expect(page.locator("#prev")).to_be_disabled()
    expect(page.locator("#evidence")).to_be_hidden()
    print(f"PASS · {mode} · 14 cues, approval gate, map, {len(receipts)} audits and restart")
    return receipts
