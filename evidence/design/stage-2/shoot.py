"""Headless-browser check and screenshots for the stage-2 counter page.

Drives the page at <base_url>/ in Playwright Chromium, checks the behaviour the
specification names, and writes one screenshot per state and width into --out.
Exits 0 when every check passes, 1 otherwise.

    python evidence/design/stage-2/shoot.py http://127.0.0.1:18300 --out evidence/design/stage-2
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

WIDTHS = (375, 768, 1280)
VALUE = '[data-testid="counter-value"]'
BUTTON = '[data-testid="increment-button"]'


class Checks:
    def __init__(self):
        self.failures = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            self.failures += 1
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" -- {detail}" if detail and not ok else ""), flush=True)


def api(base: str, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else b""
    req = urllib.request.Request(base + path, data=data if method == "POST" else None, method=method,
                                 headers={"Content-Type": "application/json"} if body is not None else {})
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def reset(base: str, value: int) -> None:
    api(base, "POST", "/_test/reset", {"value": value})


def text(page: Page) -> str:
    return page.locator(VALUE).inner_text()


def wait_value(page: Page, value: int) -> None:
    page.wait_for_function(
        "([sel, v]) => document.querySelector(sel).textContent === v", arg=[VALUE, str(value)], timeout=5000)


def no_hscroll(page: Page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def run_width(browser, base: str, out: Path, width: int, c: Checks, scheme: str = "light") -> None:
    host = urlsplit(base).netloc
    ctx = browser.new_context(viewport={"width": width, "height": 800}, color_scheme=scheme)
    page = ctx.new_page()
    foreign: list[str] = []
    posts: list[str] = []
    errors: list[str] = []
    page.on("request", lambda r: foreign.append(r.url) if urlsplit(r.url).netloc not in (host, "") and not r.url.startswith("data:") else None)
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    tag = f"{width}" if scheme == "light" else f"{width}-dark"

    def shot(state: str) -> None:
        path = out / f"{state}-{tag}.png"
        page.screenshot(path=str(path), full_page=True)
        print(f"  screenshot {path.as_posix()}", flush=True)

    # Loaded: server value is there at first paint and after the on-load read.
    reset(base, 7)
    page.goto(base + "/", wait_until="domcontentloaded")
    c.check(f"[{tag}] counter-value holds the integer at first paint", text(page) == "7", repr(text(page)))
    page.wait_for_load_state("networkidle")
    c.check(f"[{tag}] loaded value is 7", text(page) == "7", repr(text(page)))
    c.check(f"[{tag}] only the two named test ids exist",
            page.evaluate("[...document.querySelectorAll('[data-testid]')].map(e => e.dataset.testid).sort().join(',')")
            == "counter-value,increment-button")
    c.check(f"[{tag}] no horizontal scroll (loaded)", no_hscroll(page))
    shot("loaded")

    # Success: one click -> one POST -> returned value shown.
    posts.clear()
    page.locator(BUTTON).click()
    wait_value(page, 8)
    page.wait_for_load_state("networkidle")
    c.check(f"[{tag}] one click sends exactly one POST", len(posts) == 1, str(posts))
    c.check(f"[{tag}] server agrees after click", api(base, "GET", "/counter") == {"value": 8})
    shot("incremented")

    # Keyboard: from a fresh focus, Tab reaches the button first; Enter increments once.
    page.reload(wait_until="networkidle")
    page.keyboard.press("Tab")
    focused = page.evaluate("document.activeElement && document.activeElement.dataset.testid")
    c.check(f"[{tag}] Tab focuses the increment button", focused == "increment-button", repr(focused))
    posts.clear()
    page.keyboard.press("Enter")
    wait_value(page, 9)
    c.check(f"[{tag}] Enter sends exactly one POST", len(posts) == 1, str(posts))
    shot("keyboard-focus")

    # Rapid clicks: none lost, final display is the last increment.
    posts.clear()
    for _ in range(10):
        page.locator(BUTTON).click()
    wait_value(page, 19)
    page.wait_for_load_state("networkidle")
    c.check(f"[{tag}] 10 rapid clicks send 10 POSTs and show 19", len(posts) == 10 and text(page) == "19",
            f"posts={len(posts)} shown={text(page)!r}")
    c.check(f"[{tag}] server agrees after 10 rapid clicks", api(base, "GET", "/counter") == {"value": 19})

    # Another client's increments appear after reload.
    api(base, "POST", "/counter/increment")
    api(base, "POST", "/counter/increment")
    page.reload(wait_until="networkidle")
    c.check(f"[{tag}] reload shows another client's increments", text(page) == "21", repr(text(page)))

    # Large value: plain digits, no overflow.
    reset(base, 1_000_000)
    page.reload(wait_until="networkidle")
    c.check(f"[{tag}] large value shown as plain digits", text(page) == "1000000", repr(text(page)))
    c.check(f"[{tag}] no horizontal scroll (large)", no_hscroll(page))
    one_line = page.evaluate(
        "sel => { const e = document.querySelector(sel); const fs = parseFloat(getComputedStyle(e).fontSize);"
        " return e.getBoundingClientRect().height < fs * 1.6; }", VALUE)
    c.check(f"[{tag}] large value fits on one line", one_line)
    shot("large-value")

    # Load error: the on-load read fails; last known value stays, dimmed, with a message.
    reset(base, 7)
    page.route(re.compile(r".*/counter$"), lambda route: route.abort())
    page.reload(wait_until="networkidle")
    page.wait_for_selector(".retry:not([hidden])", timeout=5000)
    c.check(f"[{tag}] load error keeps an integer in counter-value", re.fullmatch(r"\d+", text(page)) is not None,
            repr(text(page)))
    shot("load-error")
    page.unroute(re.compile(r".*/counter$"))
    page.locator(".retry").click()
    page.wait_for_selector(".retry[hidden]", state="attached", timeout=5000)
    c.check(f"[{tag}] Try again clears the load error", text(page) == "7", repr(text(page)))

    # Increment error: the click fails; value unchanged, message shown.
    page.route(re.compile(r".*/counter/increment$"), lambda route: route.abort())
    page.locator(BUTTON).click()
    page.wait_for_selector(".retry:not([hidden])", timeout=5000)
    c.check(f"[{tag}] increment error keeps the last value", text(page) == "7", repr(text(page)))
    c.check(f"[{tag}] no horizontal scroll (error)", no_hscroll(page))
    shot("increment-error")
    page.unroute(re.compile(r".*/counter/increment$"))

    c.check(f"[{tag}] nothing loaded from other hosts", not foreign, str(foreign[:3]))
    c.check(f"[{tag}] no console errors besides the forced failures",
            all("ERR_FAILED" in e or "Failed to load" in e for e in errors), str(errors[:3]))
    ctx.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url")
    parser.add_argument("--out", default="evidence/design/stage-2")
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    c = Checks()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in WIDTHS:
            run_width(browser, base, out, width, c)
        run_width(browser, base, out, 375, c, scheme="dark")
        browser.close()
    print("all checks passed" if not c.failures else f"{c.failures} check(s) failed", flush=True)
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
