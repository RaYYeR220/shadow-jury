"""Concurrency check for the stage-3 counter: browser clicks racing an API burst.

For each seed (0 and 7 by default): reset the counter, open 3 browser pages, and have
each page click the increment button 10 times while 20 API clients fire one increment
each at the same moment (released together once the clicking is under way). Then:

  - the server value is seed + 50 (no lost increments, R3.2/R3.8);
  - the 50 increment responses (30 to the pages, 20 to the API) are exactly
    seed+1 .. seed+50, each once, all HTTP 200;
  - every value a page displayed after its first load is a value the server returned
    to that page (its GET /counter or one of its own increments), and the display never
    went backwards;
  - each page ends showing the highest value returned to it, and after a reload every
    page shows seed + 50.

Exits 0 when every check passes, 1 otherwise.

    python evidence/design/stage-3/concurrency_check.py http://127.0.0.1:18300 [--seeds 0 7]
"""
from __future__ import annotations

import argparse
import http.client
import json
import sys
import threading
import time
import urllib.parse

from playwright.sync_api import sync_playwright

VALUE = '[data-testid="counter-value"]'
BUTTON = '[data-testid="increment-button"]'
PAGES = 3
CLICKS_PER_PAGE = 10
API_CLIENTS = 20
RELEASE_AFTER_ROUND = 3  # API burst is released after this many rounds of clicks

# Records every text the counter element shows, starting from the server-rendered one.
RECORD_DISPLAY = """
document.addEventListener("DOMContentLoaded", () => {
  const el = document.querySelector('[data-testid="counter-value"]');
  window.__shown = [el.textContent];
  new MutationObserver(() => window.__shown.push(el.textContent))
    .observe(el, { childList: true, characterData: true, subtree: true });
});
"""


class Checks:
    def __init__(self):
        self.failures = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            self.failures += 1
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" -- {detail}" if detail and not ok else ""), flush=True)


PORTS_EXHAUSTED = 10048  # WSAEADDRINUSE: this machine ran out of ephemeral client ports


def connect(host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    """Open a connection, retrying only when the client host has no free local port.

    Nothing has been sent at that point, so a retry can never double-count an increment.
    """
    for attempt in range(40):
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.connect()
            return conn
        except OSError as exc:
            conn.close()
            if getattr(exc, "winerror", None) != PORTS_EXHAUSTED or attempt == 39:
                raise
            time.sleep(0.5)
    raise AssertionError("unreachable")


class Api:
    def __init__(self, base: str):
        parts = urllib.parse.urlsplit(base)
        self.host, self.port = parts.hostname, parts.port or 80

    def call(self, method: str, path: str, body: bytes | None = None) -> tuple[int, dict | None]:
        conn = connect(self.host, self.port, 10)
        headers = {"Content-Type": "application/json"} if body else {}
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
        finally:
            conn.close()

    def reset(self, value: int) -> None:
        status, _ = self.call("POST", "/_test/reset", json.dumps({"value": value}).encode())
        assert status == 204, status

    def read(self) -> int:
        return self.call("GET", "/counter")[1]["value"]


def api_burst(api: Api, release: threading.Event, results: list) -> list[threading.Thread]:
    """Start API_CLIENTS threads that each send one increment the moment `release` is set."""
    ready = threading.Barrier(API_CLIENTS + 1)

    def client() -> None:
        ready.wait()
        release.wait()
        try:
            results.append(api.call("POST", "/counter/increment"))
        except OSError as exc:
            results.append((f"transport error {exc!r}", None))

    threads = [threading.Thread(target=client, daemon=True) for _ in range(API_CLIENTS)]
    for t in threads:
        t.start()
    ready.wait()
    return threads


def run_seed(browser, base: str, seed: int, c: Checks) -> None:
    api = Api(base)
    api.reset(seed)
    tag = f"[seed {seed}]"
    total = PAGES * CLICKS_PER_PAGE + API_CLIENTS

    ctx = browser.new_context()
    ctx.add_init_script(RECORD_DISPLAY)
    pages, returned = [], []
    for _ in range(PAGES):
        page = ctx.new_page()
        got: list = []
        page.on("response", lambda r, got=got: got.append(r)
                if urllib.parse.urlsplit(r.url).path in ("/counter", "/counter/increment") else None)
        page.goto(base + "/", wait_until="networkidle")
        pages.append(page)
        returned.append(got)

    release = threading.Event()
    api_results: list = []
    threads = api_burst(api, release, api_results)
    for round_no in range(CLICKS_PER_PAGE):
        if round_no == RELEASE_AFTER_ROUND:
            release.set()
        for page in pages:
            page.locator(BUTTON).click()
    release.set()
    for t in threads:
        t.join(timeout=15)
    for page in pages:
        page.wait_for_load_state("networkidle")
        page.wait_for_function("() => !document.querySelector('[data-testid=\"counter-value\"]').hasAttribute('aria-busy')",
                               timeout=5000)

    final = api.read()
    c.check(f"{tag} server equals seed + {total}", final == seed + total, f"got {final}")

    api_ok = [v["value"] for s, v in api_results if s == 200 and v]
    c.check(f"{tag} all {API_CLIENTS} API increments returned 200", len(api_ok) == API_CLIENTS,
            str([s for s, _ in api_results if s != 200][:3]))

    page_values, page_bad = [], []
    for i, got in enumerate(returned):
        incs = [r for r in got if urllib.parse.urlsplit(r.url).path == "/counter/increment"]
        if len(incs) != CLICKS_PER_PAGE or any(r.status != 200 for r in incs):
            page_bad.append(f"page {i}: {len(incs)} increments, statuses {[r.status for r in incs]}")
        page_values.append([r.json()["value"] for r in incs if r.status == 200])
    c.check(f"{tag} each page sent exactly {CLICKS_PER_PAGE} increments, all 200", not page_bad, "; ".join(page_bad))

    every = sorted(api_ok + [v for vals in page_values for v in vals])
    c.check(f"{tag} the {total} responses are exactly {seed + 1}..{seed + total}, each once",
            every == list(range(seed + 1, seed + total + 1)),
            f"missing={sorted(set(range(seed + 1, seed + total + 1)) - set(every))[:5]} "
            f"duplicates={sorted({v for v in every if every.count(v) > 1})[:5]}")

    for i, page in enumerate(pages):
        reads = [r.json()["value"] for r in returned[i]
                 if urllib.parse.urlsplit(r.url).path == "/counter" and r.status == 200]
        allowed = {str(v) for v in reads + page_values[i]}
        shown = page.evaluate("window.__shown")
        after_load = shown[1:] if reads else shown  # first entry is the server-rendered value
        foreign = [s for s in after_load if s not in allowed]
        c.check(f"{tag} page {i}: every displayed value was returned to this page", not foreign,
                f"foreign={foreign[:5]} allowed={sorted(allowed)[:12]}")
        as_ints = [int(s) for s in shown if s.isdigit()]
        c.check(f"{tag} page {i}: display never went backwards", as_ints == sorted(as_ints), str(shown))
        expected_end = str(max(page_values[i])) if page_values[i] else None
        c.check(f"{tag} page {i}: ends on the highest value returned to it ({expected_end})",
                page.locator(VALUE).inner_text() == expected_end, repr(page.locator(VALUE).inner_text()))

    for i, page in enumerate(pages):
        page.reload(wait_until="networkidle")
        c.check(f"{tag} page {i}: after reload shows {seed + total}",
                page.locator(VALUE).inner_text() == str(seed + total), repr(page.locator(VALUE).inner_text()))
    ctx.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url")
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 7])
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")
    c = Checks()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for seed in args.seeds:
            run_seed(browser, base, seed, c)
        browser.close()
    print("all checks passed" if not c.failures else f"{c.failures} check(s) failed", flush=True)
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
