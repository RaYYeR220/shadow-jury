"""Stage 2, Dashboard: the user-facing walk, in a real browser (Playwright, Chromium, headless).

Base address: EXPOSURE_BASE (default http://127.0.0.1:18401). Every test is named after the sentence it checks.
"""
from __future__ import annotations

import os
import re
import time
import uuid

import httpx
import pytest
from playwright.sync_api import sync_playwright

BASE = os.environ.get("EXPOSURE_BASE", "http://127.0.0.1:18401").rstrip("/")
HOST = httpx.URL(BASE).host
FEED, SCAN, OPS, T1, T2 = "tok-feed-0001", "tok-scan-0001", "tok-ops-0001", "tok-team-t1", "tok-team-t2"
ECOS = ("plain", "wren", "heron", "crane")
FIRST = {"plain": "1.0.0", "wren": "1.0.0-rc.1", "heron": "1.0", "crane": "1.0-1"}
INT = re.compile(r"(0|[1-9][0-9]*)")
SUMMARY = {"summary-day": "day", "summary-open-exposures": "open_exposures", "summary-overdue": "overdue",
           "summary-exploited-open": "exploited_open", "summary-risk": "risk"}


class Api:
    def __init__(self):
        self.c = httpx.Client(base_url=BASE, timeout=15)

    def post(self, path, body, token=None):
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        if not path.startswith("/_test/"):
            h["Idempotency-Key"] = "ui-" + uuid.uuid4().hex
        r = self.c.post(path, json=body, headers=h)
        assert r.status_code < 300, (path, body, r.status_code, r.text[:300])
        return r

    def get(self, path, token=OPS, **params):
        r = self.c.get(path, headers={"Authorization": f"Bearer {token}"}, params=params or None)
        assert r.status_code == 200, (path, r.status_code, r.text[:300])
        return r.json()

    def first50(self, eco=None):
        p = {"limit": 50}
        if eco:
            p["ecosystem"] = eco
        return self.get("/exposures", **p)["exposures"]


def seed(api: Api):
    """64 deployments; plain and heron libz everywhere, wren and crane on some; one advisory exploited and
    some exposures overdue, so every state shows."""
    deps = [{"deployment_id": f"e{i:02d}", "team_id": "t1" if i % 2 else "t2", "criticality": 1 + i % 5,
             "windows": [i % 7]} for i in range(64)]
    api.post("/_test/reset", {"teams": [{"team_id": "t1", "token": T1}, {"team_id": "t2", "token": T2}],
                              "deployments": deps, "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS})
    for eco in ECOS:
        api.post("/releases", {"ecosystem": eco, "package": "libz", "version": FIRST[eco], "day": 0}, FEED)
    api.post("/advisories", {"advisory_id": "AH", "ecosystem": "heron", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}], "severity": 95, "likelihood": 50,
                             "day": 0}, FEED)
    api.post("/advisories", {"advisory_id": "AP", "ecosystem": "plain", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}], "severity": 30, "likelihood": 40,
                             "day": 0}, FEED)
    api.post("/advisories", {"advisory_id": "AW", "ecosystem": "wren", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}], "severity": 75, "likelihood": 20,
                             "day": 0}, FEED)
    api.post("/advisories", {"advisory_id": "AC", "ecosystem": "crane", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}], "severity": 50, "likelihood": 10,
                             "day": 0}, FEED)
    for i in range(64):
        pk = [{"package": "libz", "version": FIRST["plain"]},
              {"ecosystem": "heron", "package": "libz", "version": "1.0.0" if i % 3 else FIRST["heron"]}]
        if i % 4 == 0:
            pk.append({"ecosystem": "wren", "package": "libz", "version": FIRST["wren"] + "+b.1"})
        if i % 8 == 1:
            pk.append({"ecosystem": "crane", "package": "libz", "version": FIRST["crane"]})
        api.post(f"/deployments/e{i:02d}/scans", {"day": 1, "packages": pk}, SCAN)
    api.post("/advisories/AW/exploited", {"day": 2}, FEED)
    # day 20: the heron exposures (fix_by 8) are overdue
    api.post("/releases", {"package": "libz", "version": "1.0.1", "day": 20}, FEED)


@pytest.fixture(scope="module")
def api():
    a = Api()
    seed(a)
    yield a
    a.c.close()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.foreign = []
    pg.on("request", lambda r: pg.foreign.append(r.url) if httpx.URL(r.url).host not in (HOST, "") and
          not r.url.startswith(("data:", "blob:", "about:")) else None)
    pg.goto(f"{BASE}/dashboard", wait_until="load")
    yield pg
    ctx.close()


def tid(page, t):
    return page.locator(f'[data-testid="{t}"]')


def until(fn, what, timeout=10.0, page=None):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            last = fn()
            if last is True:
                return
        except Exception as e:  # the page is still rendering
            last = e
        time.sleep(0.1)
    raise AssertionError(f"{what} (last: {last!r})")


def visible_fleet(page):
    """data-testids of visible summary-* and exposure-* elements."""
    return page.evaluate("""() => Array.from(document.querySelectorAll('[data-testid]'))
        .filter(e => /^(summary-|exposure-)/.test(e.getAttribute('data-testid')))
        .filter(e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                       return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; })
        .map(e => e.getAttribute('data-testid'))""")


def open_with(page, token):
    tid(page, "dashboard-token").fill(token)
    tid(page, "dashboard-open").click()


def rows(page):
    return page.evaluate("""() => { const c = document.querySelector('[data-testid="exposures"]');
        return c ? Array.from(c.children).map(e => e.getAttribute('data-testid')) : null; }""")


def want_rows(exps):
    return [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in exps]


def state_of(e):
    return "exploited" if e["exploited"] else "overdue" if e["overdue"] else "open"


def check_rows(page, exps):
    for e in exps:
        k = f"exposure-{e['deployment_id']}/{e['advisory_id']}"
        got = {s: tid(page, f"{k}-{s}").inner_text().strip() for s in ("package", "version", "due", "state")}
        want = {"package": f"{e['ecosystem']} {e['package']}", "version": e["version"], "due": str(e["fix_by"]),
                "state": state_of(e)}
        assert got == want, (k, got, want)


# --- tests ----------------------------------------------------------------------------------

def test_dash_page_has_its_controls(api, page):
    for t in ("dashboard-token", "dashboard-open"):
        assert tid(page, t).count() == 1 and tid(page, t).is_visible(), t
    assert tid(page, "dashboard-token").evaluate("e => e.tagName") == "INPUT"
    sel = tid(page, "exposures-ecosystem")
    assert sel.count() == 1 and sel.evaluate("e => e.tagName") == "SELECT"
    vals = sel.evaluate("e => Array.from(e.options).map(o => o.value)")
    assert sorted(vals) == sorted(["", *ECOS]) and len(vals) == 5, vals


def test_dash_nothing_of_the_fleet_visible_before_open(api, page):
    page.wait_for_timeout(500)
    assert visible_fleet(page) == []
    err = tid(page, "dashboard-error")
    assert err.count() == 0 or not err.is_visible()


@pytest.mark.parametrize("token", ["not-a-token", FEED, SCAN, T1])
def test_dash_error_when_token_is_not_ops(api, page, token):
    open_with(page, token)
    err = tid(page, "dashboard-error")
    until(lambda: err.count() == 1 and err.is_visible(), "dashboard-error becomes visible")
    assert err.inner_text().strip(), "dashboard-error has no message"
    page.wait_for_timeout(300)
    assert visible_fleet(page) == [], "part of the fleet is shown with the error"


def test_dash_open_shows_summary(api, page):
    s = api.get("/summary")
    open_with(page, OPS)
    until(lambda: tid(page, "summary-day").is_visible(), "summary-day becomes visible")
    for t, f in SUMMARY.items():
        txt = tid(page, t).inner_text().strip()
        assert INT.fullmatch(txt), (t, txt)
        assert int(txt) == s[f], (t, txt, s[f])
    err = tid(page, "dashboard-error")
    assert err.count() == 0 or not err.is_visible()


def test_dash_rows_are_first_50_in_order(api, page):
    exps = api.first50()
    assert len(exps) == 50
    open_with(page, OPS)
    until(lambda: rows(page) == want_rows(exps), "exposures shows the first 50 of GET /exposures in order")
    check_rows(page, exps)


def test_dash_row_states_cover_exploited_overdue_open(api, page):
    states = {state_of(e) for e in api.get("/exposures", limit=500)["exposures"]}
    assert states == {"exploited", "overdue", "open"}, states   # the seed shows all three
    for eco in ECOS:
        exps = api.first50(eco)
        open_with(page, OPS) if eco == "plain" else None
        tid(page, "exposures-ecosystem").select_option(eco)
        until(lambda: rows(page) == want_rows(exps), f"rows for {eco}")
        check_rows(page, exps)


@pytest.mark.parametrize("eco", ["", *ECOS])
def test_dash_choosing_ecosystem_shows_matching(api, page, eco):
    open_with(page, OPS)
    until(lambda: tid(page, "summary-day").is_visible(), "opened")
    if eco:
        tid(page, "exposures-ecosystem").select_option("heron" if eco != "heron" else "crane")
        until(lambda: rows(page) is not None and rows(page) != [], "rows shown")
    tid(page, "exposures-ecosystem").select_option(eco)
    exps = api.first50(eco or None)
    until(lambda: rows(page) == want_rows(exps), f"rows for ecosystem {eco!r}")


def test_dash_refresh_keeps_token_and_filter(api, page):
    open_with(page, OPS)
    tid(page, "exposures-ecosystem").select_option("crane")
    until(lambda: rows(page) == want_rows(api.first50("crane")), "crane rows")
    before = len(rows(page))
    # the fleet changes behind the page
    for i in range(16, 24):
        api.post(f"/deployments/e{i:02d}/scans",
                 {"day": 21, "packages": [{"package": "libz", "version": "1.0.0"},
                                          {"ecosystem": "crane", "package": "libz", "version": "1.0-1"}]}, SCAN)
    after = api.first50("crane")
    assert len(after) > before
    tid(page, "dashboard-token").evaluate("e => e.blur()")
    tid(page, "dashboard-refresh").click()
    until(lambda: rows(page) == want_rows(after), "refresh shows the new crane rows")
    assert tid(page, "exposures-ecosystem").input_value() == "crane"
    assert tid(page, "dashboard-token").input_value() == OPS
    s = api.get("/summary")
    until(lambda: int(tid(page, "summary-open-exposures").inner_text().strip()) == s["open_exposures"],
          "refresh shows the new summary")


def test_dash_wrong_token_after_open_hides_fleet(api, page):
    open_with(page, OPS)
    until(lambda: tid(page, "summary-day").is_visible(), "opened")
    open_with(page, "wrong-token")
    until(lambda: tid(page, "dashboard-error").is_visible(), "error shown")
    page.wait_for_timeout(300)
    assert visible_fleet(page) == []


def test_dash_loads_nothing_from_other_hosts(api, page):
    open_with(page, OPS)
    until(lambda: tid(page, "summary-day").is_visible(), "opened")
    tid(page, "exposures-ecosystem").select_option("wren")
    page.wait_for_timeout(500)
    assert page.foreign == [], page.foreign
