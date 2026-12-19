"""Sealed black-box suite, toy stage 2 (one page, one button). Python stdlib + Playwright (Chromium).

Every test is named after the requirement it checks (J2.x in evidence/stage-2/jury-map.md).
Elements are located only by the exact data-testid values from the specification.

    python ui_suite.py --base-url http://127.0.0.1:18421 [--out result.json] [--only NAME ...]
"""
from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import time
import traceback
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

LIMIT_S = 5.0
VALUE_ID = "counter-value"
BUTTON_ID = "increment-button"


class Fail(AssertionError):
    pass


def expect(cond, msg):
    if not cond:
        raise Fail(msg)


# --- HTTP helpers ------------------------------------------------------------------------------
class Api:
    def __init__(self, base_url):
        u = urlsplit(base_url)
        self.host, self.port = u.hostname, u.port or 80

    def request(self, method, path, body=None, headers=None, limit=LIMIT_S):
        for attempt in range(40):  # retry only a client-side local-port shortage
            conn = http.client.HTTPConnection(self.host, self.port, timeout=limit + 5)
            t0 = time.monotonic()
            try:
                conn.connect()
                break
            except OSError as e:
                conn.close()
                local = getattr(e, "winerror", None) in (10048, 10049, 10055) or e.errno in (98, 99, 105)
                if not local or attempt == 39:
                    raise Fail(f"{method} {path} could not connect: {e}")
                time.sleep(0.25)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            data = r.read()
            status, hdrs = r.status, {k.lower(): v for k, v in r.getheaders()}
        except Exception as e:  # noqa: BLE001
            raise Fail(f"{method} {path} failed: {type(e).__name__}: {e}")
        finally:
            conn.close()
        el = time.monotonic() - t0
        expect(el <= limit, f"{method} {path} took {el:.2f}s, over {limit:.0f}s")
        return status, hdrs, data

    def value(self):
        s, h, d = self.request("GET", "/counter")
        expect(s == 200, f"GET /counter -> {s}")
        return json.loads(d)["value"]

    def increment(self):
        s, h, d = self.request("POST", "/counter/increment")
        expect(s == 200, f"POST /counter/increment -> {s}")
        return json.loads(d)["value"]

    def reset(self, v):
        s, h, d = self.request("POST", "/_test/reset", json.dumps({"value": v}).encode(),
                               {"Content-Type": "application/json"}, limit=10)
        expect(s == 204, f"reset -> {s}")


# --- browser helpers ---------------------------------------------------------------------------
class Page:
    """One browser client: a fresh context, a request log, and every non-origin request blocked."""

    def __init__(self, browser, base_url):
        self.base = base_url.rstrip("/")
        origin = urlsplit(self.base)
        self.origin = (origin.hostname, origin.port)
        self.ctx = browser.new_context()
        self.requests = []      # (method, path) for same-origin requests
        self.foreign = []       # urls of requests to any other origin
        self.failed = []        # same-origin responses >= 400 (favicon ignored)
        self.ctx.route("**/*", self._route)
        self.page = self.ctx.new_page()
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)

    def _same(self, url):
        u = urlsplit(url)
        if u.scheme in ("data", "blob", "about"):
            return True
        return (u.hostname, u.port) == self.origin

    def _route(self, route):
        if self._same(route.request.url):
            route.continue_()
        else:
            self.foreign.append(route.request.url)
            route.abort()

    def _on_request(self, req):
        if self._same(req.url):
            self.requests.append((req.method, urlsplit(req.url).path))

    def _on_response(self, resp):
        if self._same(resp.url) and resp.status >= 400 and not urlsplit(resp.url).path.endswith("favicon.ico"):
            self.failed.append(f"{resp.request.method} {urlsplit(resp.url).path} -> {resp.status}")

    def goto(self):
        self.page.goto(self.base + "/", wait_until="load", timeout=LIMIT_S * 1000 * 2)

    def reload(self):
        self.page.reload(wait_until="load", timeout=LIMIT_S * 1000 * 2)

    def value_loc(self):
        return self.page.locator(f'[data-testid="{VALUE_ID}"]')

    def button_loc(self):
        return self.page.locator(f'[data-testid="{BUTTON_ID}"]')

    def shown(self):
        loc = self.value_loc()
        if loc.count() != 1:
            return None
        return loc.inner_text(timeout=2000)

    def wait_shows(self, value, what):
        want = str(value)
        deadline = time.monotonic() + LIMIT_S
        last = None
        while time.monotonic() < deadline:
            try:
                last = self.shown()
            except Exception as e:  # noqa: BLE001
                last = f"<{type(e).__name__}>"
            if last is not None and last.strip() == want:
                return
            time.sleep(0.1)
        raise Fail(f"{what}: [data-testid={VALUE_ID}] must show exactly {want!r} within {LIMIT_S:.0f}s; it shows {last!r}")

    def click(self):
        self.button_loc().click(timeout=LIMIT_S * 1000)

    def count(self, method, path):
        return sum(1 for m, p in self.requests if m == method and p == path)

    def close(self):
        self.ctx.close()


# --- tests -------------------------------------------------------------------------------------
TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def J2_01_page_served_at_root_as_html(env):
    s, h, d = env.api.request("GET", "/")
    expect(s == 200, f"GET / must be 200, got {s}")
    ct = h.get("content-type", "").lower()
    expect(ct.startswith("text/html"), f"GET / must be an HTML page, Content-Type {ct!r}")


@test
def J2_02_page_load_shows_current_value(env):
    env.api.reset(7)
    p = env.page()
    p.goto()
    p.wait_shows(7, "after reset to 7, loading /")


@test
def J2_03_page_load_reads_value_from_GET_counter(env):
    env.api.reset(4321)
    p = env.page()
    p.goto()
    p.wait_shows(4321, "after reset to 4321, loading /")
    expect(p.count("GET", "/counter") >= 1,
           f"on page load the page must read the value from GET /counter; same-origin requests were {p.requests}")


@test
def J2_04_value_text_contains_only_the_integer(env):
    for v in (0, 1_000_000, 42):
        env.api.reset(v)
        p = env.page()
        p.goto()
        p.wait_shows(v, f"after reset to {v}")
        text = p.shown()
        expect(re.fullmatch(r"\s*\d+\s*", text or "") is not None,
               f"[data-testid={VALUE_ID}] must contain only the integer; got {text!r}")
        p.close()


@test
def J2_05_testids_unique_visible_and_exact(env):
    env.api.reset(5)
    p = env.page()
    p.goto()
    p.wait_shows(5, "after reset to 5")
    expect(p.value_loc().count() == 1, f"exactly one [data-testid={VALUE_ID}] expected, found {p.value_loc().count()}")
    expect(p.button_loc().count() == 1, f"exactly one [data-testid={BUTTON_ID}] expected, found {p.button_loc().count()}")
    expect(p.value_loc().is_visible(), f"[data-testid={VALUE_ID}] must be visible")
    expect(p.button_loc().is_visible(), f"[data-testid={BUTTON_ID}] must be visible")
    expect(p.button_loc().is_enabled(), f"[data-testid={BUTTON_ID}] must be enabled")


@test
def J2_06_increment_element_is_a_button(env):
    env.api.reset(5)
    p = env.page()
    p.goto()
    p.wait_shows(5, "after reset to 5")
    info = p.button_loc().evaluate(
        "e => ({tag: e.tagName, type: (e.getAttribute('type') || '').toLowerCase(), role: e.getAttribute('role') || ''})")
    ok = info["tag"] == "BUTTON" or info["role"] == "button" or (
        info["tag"] == "INPUT" and info["type"] in ("button", "submit"))
    expect(ok, f"[data-testid={BUTTON_ID}] must be a button; it is {info}")


@test
def J2_07_click_posts_increment_once_and_shows_returned_value(env):
    env.api.reset(7)
    p = env.page()
    p.goto()
    p.wait_shows(7, "after reset to 7")
    before = p.count("POST", "/counter/increment")
    p.click()
    p.wait_shows(8, "after one click from 7")
    time.sleep(0.5)
    n = p.count("POST", "/counter/increment") - before
    expect(n == 1, f"one click must call POST /counter/increment exactly once; it called it {n} times")
    expect(env.api.value() == 8, f"server value after one click from 7 must be 8, is {env.api.value()}")


@test
def J2_08_click_displays_the_returned_value_not_a_local_count(env):
    env.api.reset(7)
    p = env.page()
    p.goto()
    p.wait_shows(7, "after reset to 7")
    env.api.increment()
    env.api.increment()           # another client moves the server to 9
    p.click()
    p.wait_shows(10, "page loaded at 7, another client incremented twice, then one click")
    env.api.reset(100)            # the server is reseeded behind the page's back
    p.click()
    p.wait_shows(101, "after a reset to 100 behind the page, one click")
    expect(env.api.value() == 101, "server value must be 101")


@test
def J2_09_each_click_is_one_increment(env):
    env.api.reset(20)
    p = env.page()
    p.goto()
    p.wait_shows(20, "after reset to 20")
    for k in range(1, 6):
        p.click()
        p.wait_shows(20 + k, f"after click {k} from 20")
    time.sleep(0.5)
    n = p.count("POST", "/counter/increment")
    expect(n == 5, f"5 clicks must make exactly 5 POST /counter/increment; made {n}")
    expect(env.api.value() == 25, f"server value after 5 clicks from 20 must be 25, is {env.api.value()}")


@test
def J2_10_quick_successive_clicks_all_count(env):
    env.api.reset(50)
    p = env.page()
    p.goto()
    p.wait_shows(50, "after reset to 50")
    p.click()
    p.click()
    p.click()
    deadline = time.monotonic() + LIMIT_S
    while time.monotonic() < deadline and env.api.value() != 53:
        time.sleep(0.1)
    expect(env.api.value() == 53, f"3 quick clicks from 50 must leave the server at 53, it is {env.api.value()}")
    time.sleep(0.5)
    n = p.count("POST", "/counter/increment")
    expect(n == 3, f"3 quick clicks must make exactly 3 POST /counter/increment; made {n}")
    p.wait_shows(53, "after 3 quick clicks from 50 have all answered")


@test
def J2_11_reload_shows_increments_from_another_client(env):
    env.api.reset(3)
    p = env.page()
    p.goto()
    p.wait_shows(3, "after reset to 3")
    for _ in range(4):
        env.api.increment()
    p.reload()
    p.wait_shows(7, "page at 3, another client (API) incremented 4 times, reload")
    other = env.page()
    other.goto()
    other.wait_shows(7, "a second browser loading the page")
    other.click()
    other.wait_shows(8, "second browser clicks once")
    p.reload()
    p.wait_shows(8, "first browser reloads after the second browser's click")


@test
def J2_12_page_uses_no_external_assets(env):
    env.api.reset(11)
    p = env.page()
    p.goto()
    p.wait_shows(11, "after reset to 11, with every non-container request blocked")
    expect(not p.foreign, f"the page must load nothing from outside the container; it requested {p.foreign[:5]}")
    p.click()
    p.wait_shows(12, "click with every non-container request blocked")
    expect(not p.foreign, f"the page must load nothing from outside the container; it requested {p.foreign[:5]}")
    expect(not p.failed, f"every asset the page requests from the container must load; failures: {p.failed[:5]}")


@test
def J2_13_api_contract_unchanged_alongside_page(env):
    env.api.reset(7)
    s, h, d = env.api.request("GET", "/health")
    expect(s == 200 and json.loads(d).get("status") == "ok", "GET /health must stay 200 {\"status\":\"ok\"}")
    expect(h.get("content-type", "").lower().split(";")[0].strip() == "application/json", "health must stay JSON")
    expect(env.api.increment() == 8 and env.api.increment() == 9 and env.api.value() == 9,
           "from 7: increment, increment, read must give 8, 9, 9")


@test
def J2_14_page_and_api_respond_within_limit(env):
    env.api.reset(1)
    t0 = time.monotonic()
    p = env.page()
    p.goto()
    p.wait_shows(1, "after reset to 1")
    el = time.monotonic() - t0
    expect(el <= LIMIT_S * 2, f"page load to value shown took {el:.1f}s")
    for _ in range(3):
        env.api.request("GET", "/")


class Env:
    def __init__(self, browser, base_url):
        self.browser, self.base_url = browser, base_url
        self.api = Api(base_url)
        self.pages = []

    def page(self):
        p = Page(self.browser, self.base_url)
        self.pages.append(p)
        return p

    def close_pages(self):
        for p in self.pages:
            try:
                p.close()
            except Exception:  # noqa: BLE001
                pass
        self.pages = []


def run(base_url, only=None, extra=None):
    """Run every test (and the optional extra [(name, fn(env))] list) against base_url."""
    rows = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        env = Env(browser, base_url)
        for name, fn in [(t.__name__, t) for t in TESTS] + list(extra or []):
            if only and name not in only:
                continue
            t0 = time.monotonic()
            try:
                fn(env)
                row = {"name": name, "ok": True}
            except Fail as e:
                row = {"name": name, "ok": False, "error": str(e)[:700]}
            except Exception as e:  # noqa: BLE001
                row = {"name": name, "ok": False,
                       "error": (f"{type(e).__name__}: {e}"[:500] + " | " + traceback.format_exc(limit=2)[-300:])}
            finally:
                env.close_pages()
            row["s"] = round(time.monotonic() - t0, 2)
            rows.append(row)
            print(("PASS " if row["ok"] else "FAIL ") + name + ("" if row["ok"] else ": " + row["error"]), flush=True)
        browser.close()
    return {"total": len(rows), "passed": sum(r["ok"] for r in rows), "failed": sum(not r["ok"] for r in rows),
            "tests": rows}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    res = run(a.base_url, a.only)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2)
    print(json.dumps({k: res[k] for k in ("total", "passed", "failed")}))
    return 0 if res["failed"] == 0 and res["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
