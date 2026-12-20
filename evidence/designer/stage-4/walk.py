"""In-network browser walk of the stage-4 dashboard (WI-25; R2.27-R2.31, R2-8, R3.10, R3.14-R3.19, R4-6, R4-7).

Runs inside df-harness-runner on the service network; dashcheck.py starts it.

    python walk.py --base http://designer-svc:8080 --out /work [--seed 9302]

A seeded world_4 quarter (late scans, revisions, acceptances) drives the service, so the page shows realistic data. At each
of 375, 768 and 1280 px a fresh headless Chromium page walks every named state and
saves a full-page screenshot to <out>/shots/<state>-<width>.png:

  before    nothing opened yet: no summary-* or exposure-* element exists
  refused   a team token, then an unknown token: dashboard-error only, no fleet
  empty     the ops token on day 0: real zeros, no rows, the empty message
  success   the ops token after days of the quarter: the page equals GET /summary and
            the first 50 rows of GET /exposures, field by field, in order
  filtered  each ecosystem chosen in turn equals GET /exposures?ecosystem=...
  loading   a read held in flight: the status says so, the previous values stay
  error     /summary unreachable (the browser aborts it): a separate alert,
            dashboard-error stays hidden, no fleet shown
  stale     the quarter moved on: the page still shows the old day
  refreshed dashboard-refresh re-reads with the same token and filter
  past      a day typed into dashboard-as-of (Enter): the page equals GET /summary?as_of
            and GET /exposures?as_of, via included, and says it is a past view
  past-filtered  the past day with an ecosystem chosen
  past-invalid   "1.5" typed: a field error, aria-invalid, no read, the view kept
  past-too-late  a day after the highest accepted one: the service's 422 shown as an
            alert, dashboard-error hidden, no fleet
  known     a past day with dashboard-known set: the page equals GET /summary and
            GET /exposures with as_of and known, and says "as known on day K"
  known-invalid  a known day before the as-of day: a field error, aria-invalid, no read
  known-too-late a known day after the highest accepted day: the service's 422 as an alert
  today     dashboard-as-of-today clears both days, disables known and reads today again

Every row's <id>-via cell equals the exposure's `via` joined by ", " (an em dash when
empty), and its <id>-accepted cell is "accepted until day N" for the exposure's
`accepted_until` (an em dash when null), in every state that shows rows.

Every state also checks: no horizontal overflow, no request to another host, no
console error. walk.json lists every check; the exit code is 0 only when all pass.
"""

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, "/instruments")

import httpx  # noqa: E402
import world_4  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

WIDTHS = (375, 768, 1280)
HEIGHT = 900
FLEET = '[data-testid^="summary-"], [data-testid^="exposure-"]'
ERROR = '[data-testid="dashboard-error"]'
SUMMARY_FIELDS = {"summary-day": "day", "summary-open-exposures": "open_exposures",
                  "summary-overdue": "overdue", "summary-exploited-open": "exploited_open",
                  "summary-risk": "risk"}
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")

READ_PAGE = """() => {
  const text = (id) => { const n = document.querySelector(`[data-testid="${id}"]`); return n ? n.textContent : null; };
  const visible = (id) => { const n = document.querySelector(`[data-testid="${id}"]`);
                            return !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden'; };
  const container = document.querySelector('[data-testid="exposures"]');
  const rows = container ? [...container.children].map((row) => {
    const id = row.getAttribute('data-testid') || '';
    return {id, package: text(id + '-package'), version: text(id + '-version'),
            via: text(id + '-via'), accepted: text(id + '-accepted'), due: text(id + '-due'), state: text(id + '-state'),
            visible: visible(id)};
  }) : null;
  const summary = {};
  for (const id of %s) summary[id] = {text: text(id), visible: visible(id)};
  return {rows, summary, error_visible: visible('dashboard-error'), error_text: text('dashboard-error'),
          fleet_count: document.querySelectorAll('%s').length,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          status: (document.getElementById('status') || {}).textContent || '',
          problem: document.getElementById('problem').hidden ? null
                   : document.getElementById('problem').textContent,
          as_of_error: document.getElementById('as-of-error').hidden ? null
                       : document.getElementById('as-of-error').textContent,
          as_of_invalid: document.getElementById('as-of').getAttribute('aria-invalid')};
}""" % (json.dumps(list(SUMMARY_FIELDS)), FLEET)


class Walk:
    def __init__(self, base: str, out: pathlib.Path):
        self.base = base.rstrip("/")
        self.out = out
        self.shots_dir = out / "shots"
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.checks: list = []
        self.shots: list = []
        self.http = httpx.Client(base_url=self.base, timeout=10)
        self.watch: dict = {}          # id(page) -> {"foreign", "errors", "context"}
        self.accepted_seen = 0         # rows shown with an acceptance, over every check

    # --- bookkeeping ----------------------------------------------------------

    def check(self, state: str, width, name: str, ok: bool, detail=None) -> bool:
        self.checks.append({"state": state, "width": width, "check": name, "ok": bool(ok),
                            **({"detail": detail} if detail is not None and not ok else {})})
        return ok

    def shot(self, page, state: str, width: int) -> None:
        snap = page.evaluate(READ_PAGE)
        self.check(state, width, "no horizontal overflow", snap["overflow"] <= 0, snap["overflow"])
        path = self.shots_dir / f"{state}-{width}.png"
        page.screenshot(path=str(path), full_page=True)
        self.shots.append(f"shots/{path.name}")
        if page.evaluate("() => document.documentElement.scrollHeight") > 2 * HEIGHT:
            fold = self.shots_dir / f"{state}-{width}-fold.png"     # what the first screen shows
            page.screenshot(path=str(fold))
            self.shots.append(f"shots/{fold.name}")

    # --- the service's own answers --------------------------------------------

    def api(self, path: str, token: str, **params) -> dict:
        response = self.http.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return response.json()

    def expected(self, token: str, ecosystem: str, as_of=None, known=None) -> tuple:
        day = ({} if as_of is None else {"as_of": as_of}) | ({} if known is None else {"known": known})
        params = {"limit": 50, **({"ecosystem": ecosystem} if ecosystem else {}), **day}
        return self.api("/summary", token, **day), self.api("/exposures", token, **params)["exposures"]

    # --- page checks ----------------------------------------------------------

    def no_fleet(self, page, state: str, width) -> dict:
        snap = page.evaluate(READ_PAGE)
        self.check(state, width, "no summary-* or exposure-* element", snap["fleet_count"] == 0,
                   snap["fleet_count"])
        return snap

    def matches_service(self, page, state: str, width, token: str, ecosystem: str, as_of=None,  # pylint: disable=too-many-arguments
                        known=None) -> int:
        summary, exposures = self.expected(token, ecosystem, as_of, known)
        snap = page.evaluate(READ_PAGE)
        self.check(state, width, "dashboard-error hidden", not snap["error_visible"])
        for testid, field in SUMMARY_FIELDS.items():
            got = snap["summary"][testid]
            self.check(state, width, f"{testid} = GET /summary {field}",
                       got["visible"] and got["text"] == str(summary[field]),
                       {"page": got, "api": summary[field]})
        want = [{"id": f"exposure-{x['deployment_id']}/{x['advisory_id']}",
                 "package": f"{x['ecosystem']} {x['package']}", "version": x["version"],
                 "via": ", ".join(x["via"]) if x.get("via") else "\u2014",
                 "accepted": "\u2014" if x.get("accepted_until") is None else f"accepted until day {x['accepted_until']}",
                 "due": str(x["fix_by"]),
                 "state": "exploited" if x["exploited"] else "overdue" if x["overdue"] else "open"}
                for x in exposures]
        got = [{k: row[k] for k in ("id", "package", "version", "via", "accepted", "due", "state")} for row in snap["rows"]]
        self.accepted_seen += sum(1 for x in exposures if x.get("accepted_until") is not None)
        self.check(state, width, f"every exposure has a via list ({ecosystem or 'all'})",
                   all(isinstance(x.get("via"), list) for x in exposures))
        where = (ecosystem or "all") + ("" if as_of is None else f", as_of={as_of}") + \
            ("" if known is None else f", known={known}")
        self.check(state, width, f"exposures children = first 50 of GET /exposures ({where})",
                   got == want, {"first_difference": next(
                       ({"page": g, "api": w} for g, w in zip(got, want) if g != w),
                       {"page_rows": len(got), "api_rows": len(want)})})
        self.check(state, width, "every row visible", all(row["visible"] for row in snap["rows"]))
        return len(want)

    def open_with(self, page, token: str, *, expect: str) -> None:
        page.fill('[data-testid="dashboard-token"]', token)
        page.click('[data-testid="dashboard-open"]')
        self.settle(page, expect)

    def settle(self, page, expect: str) -> None:
        """Wait until the read started by the last action has ended in ``expect``."""
        page.wait_for_function("() => !document.getElementById('status').textContent.startsWith('Reading')")
        selector = {"fleet": '[data-testid="summary-day"]', "refused": ERROR, "error": "#problem",
                    "field": "#as-of-error"}[expect]
        page.wait_for_selector(selector, state="visible")

    def choose(self, page, ecosystem: str) -> None:
        page.select_option('[data-testid="exposures-ecosystem"]', ecosystem)
        self.settle(page, "fleet")

    def set_day(self, page, text: str, *, expect: str) -> None:
        """Type a day into the as-of field and press Enter, as a person would."""
        page.fill('[data-testid="dashboard-as-of"]', text)
        page.press('[data-testid="dashboard-as-of"]', "Enter")
        self.settle(page, expect)

    def new_page(self, browser, width: int):
        context = browser.new_context(viewport={"width": width, "height": HEIGHT})
        page = context.new_page()
        foreign, errors = [], []
        page.on("request", lambda r: foreign.append(r.url) if not r.url.startswith(self.base + "/") else None)
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(self.base + "/dashboard")
        self.watch[id(page)] = {"foreign": foreign, "errors": errors, "context": context}
        return page

    def close_page(self, page, state: str, width: int) -> None:
        info = self.watch.pop(id(page))
        self.check(state, width, "no request to another host", not info["foreign"], info["foreign"][:5])
        # Chromium logs every 401/403 answer and the aborted read of the error state as
        # "Failed to load resource"; those are the states under test, not page faults.
        faults = [e for e in info["errors"] if not e.startswith("Failed to load resource")]
        self.check(state, width, "no script error", not faults, faults[:5])
        info["context"].close()


def wait_healthy(base: str, budget: float) -> None:
    started = time.monotonic()
    while time.monotonic() - started < budget:
        try:
            if httpx.get(base + "/health", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError("service not healthy")


def play_to(world, day: int) -> None:
    while world.day < day and not world.finished():
        world.step()


def main() -> int:  # pylint: disable=too-many-locals,too-many-statements
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--out", default="/work")
    parser.add_argument("--seed", type=int, default=9302)
    parser.add_argument("--day", type=int, default=30)
    parser.add_argument("--later", type=int, default=45)
    parser.add_argument("--past", type=int, default=12)
    parser.add_argument("--known", type=int, default=20)
    args = parser.parse_args()
    out = pathlib.Path(args.out)
    walk = Walk(args.base, out)
    report: dict = {"seed": args.seed}
    wait_healthy(args.base, 90)

    served = httpx.get(args.base + "/dashboard", timeout=10)
    walk.check("served", None, "GET /dashboard without a token is 200", served.status_code == 200,
               served.status_code)
    walk.check("served", None, "content-type text/html; charset=utf-8",
               served.headers.get("content-type", "").replace(" ", "").lower() == "text/html;charset=utf-8",
               served.headers.get("content-type"))
    walk.check("served", None, "content-security-policy as R2-8",
               served.headers.get("content-security-policy") == CSP, served.headers.get("content-security-policy"))

    quarter = world_4.make_quarter(args.seed, profile="interrupted")   # bundles, late scans, acceptances
    world = world_4.World(quarter, world_4.Http(args.base))   # resets the service to day 0
    ops = world.ops
    team = next(iter(world.team_tokens.values()))
    kept = {}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()

            # Day 0: before use, refused, empty.
            for width in WIDTHS:
                page = walk.new_page(browser, width)
                snap = walk.no_fleet(page, "before", width)
                walk.check("before", width, "dashboard-error hidden", not snap["error_visible"])
                walk.shot(page, "before", width)
                if width == 1280:
                    order = []
                    for _ in range(6):
                        page.keyboard.press("Tab")
                        order.append(page.evaluate("() => document.activeElement.getAttribute('data-testid')"))
                    walk.check("before", width, "Tab reaches token, open, refresh, filter, as-of, today in order",
                               order == ["dashboard-token", "dashboard-open", "dashboard-refresh",
                                         "exposures-ecosystem", "dashboard-as-of",
                                         "dashboard-as-of-today"], order)
                    label = page.evaluate("() => document.getElementById('as-of').labels[0].textContent")
                    walk.check("before", width, "the as-of field is labelled", label == "As of day", label)
                    label = page.evaluate("() => document.getElementById('known').labels[0].textContent")
                    walk.check("before", width, "the known field is labelled", label == "Known on day", label)
                walk.check("before", width, "known is disabled until an as-of day is set",
                           page.is_disabled('[data-testid="dashboard-known"]'))

                walk.open_with(page, team, expect="refused")
                snap = walk.no_fleet(page, "refused", width)
                walk.check("refused", width, "dashboard-error visible with a message",
                           snap["error_visible"] and bool((snap["error_text"] or "").strip()), snap["error_text"])
                walk.shot(page, "refused", width)
                walk.open_with(page, "not-a-token-" + str(width), expect="refused")
                walk.no_fleet(page, "refused-unknown", width)

                walk.open_with(page, ops, expect="fleet")
                rows = walk.matches_service(page, "empty", width, ops, "")
                walk.check("empty", width, "day 0 has no rows", rows == 0, rows)
                walk.check("empty", width, "empty message visible", page.is_visible("#empty"))
                walk.shot(page, "empty", width)
                walk.close_page(page, "day0", width)

            play_to(world, args.day)
            report["day"] = walk.api("/summary", ops)["day"]       # the highest accepted day

            # Mid-quarter: success, filtered, loading, error.
            for width in WIDTHS:
                page = walk.new_page(browser, width)
                walk.open_with(page, ops, expect="fleet")
                rows = walk.matches_service(page, "success", width, ops, "")
                walk.check("success", width, "rows shown", rows > 0, rows)
                walk.shot(page, "success", width)

                counts = {}
                for eco in world_4.ECOSYSTEMS:
                    walk.choose(page, eco)
                    counts[eco] = walk.matches_service(page, "filtered", width, ops, eco)
                busiest = max(counts, key=counts.get)
                walk.choose(page, busiest)
                walk.shot(page, "filtered", width)
                report.setdefault("filtered_rows", counts)

                held = []
                page.route("**/exposures?*", lambda route: held.append(route))
                page.click('[data-testid="dashboard-refresh"]')
                page.wait_for_function("() => document.getElementById('status').textContent.startsWith('Reading')")
                snap = page.evaluate(READ_PAGE)
                walk.check("loading", width, "previous values stay while reading",
                           snap["summary"]["summary-day"]["visible"] and len(snap["rows"]) == counts[busiest])
                walk.shot(page, "loading", width)
                while not held:
                    page.wait_for_timeout(10)
                held[0].continue_()
                page.unroute("**/exposures?*")
                walk.settle(page, "fleet")
                walk.matches_service(page, "loading", width, ops, busiest)

                page.route("**/summary", lambda route: route.abort())
                page.click('[data-testid="dashboard-refresh"]')
                walk.settle(page, "error")
                snap = walk.no_fleet(page, "error", width)
                walk.check("error", width, "dashboard-error stays hidden", not snap["error_visible"])
                walk.shot(page, "error", width)
                page.unroute("**/summary")
                page.click('[data-testid="dashboard-refresh"]')
                walk.settle(page, "fleet")
                walk.matches_service(page, "recovered", width, ops, busiest)
                kept[width] = (page, busiest)

            play_to(world, args.later)
            report["later_day"] = walk.api("/summary", ops)["day"]

            # The quarter moved on: stale, then refreshed with the same token and filter.
            for width, (page, eco) in kept.items():
                snap = page.evaluate(READ_PAGE)
                walk.check("stale", width, "still shows the earlier day",
                           snap["summary"]["summary-day"]["text"] == str(report["day"]),
                           snap["summary"]["summary-day"])
                walk.shot(page, "stale", width)
                page.fill('[data-testid="dashboard-token"]', "")   # Refresh keeps the opened token
                page.click('[data-testid="dashboard-refresh"]')
                walk.settle(page, "fleet")
                walk.check("refreshed", width, "filter kept",
                           page.input_value('[data-testid="exposures-ecosystem"]') == eco)
                walk.matches_service(page, "refreshed", width, ops, eco)
                walk.check("refreshed", width, "shows the later day",
                           page.text_content('[data-testid="summary-day"]') == str(report["later_day"]))
                walk.shot(page, "refreshed", width)

                if width == 1280:   # a refused token after a successful open removes the fleet
                    walk.open_with(page, team, expect="refused")
                    walk.no_fleet(page, "refused-after-open", width)
                    walk.shot(page, "refused-after-open", width)
                    walk.open_with(page, ops, expect="fleet")
                walk.close_page(page, "mid-quarter", width)

            # Reading the past: a typed day, filtered, invalid, too late, then back to today.
            # Rows whose via is more than the package itself: requirements are on screen.
            report["via_rows"] = sum(1 for x in walk.api("/exposures", ops, limit=500)["exposures"]
                                     if x.get("via") != [x["package"]])
            for width in WIDTHS:
                page = walk.new_page(browser, width)
                walk.open_with(page, ops, expect="fleet")
                walk.set_day(page, str(args.past), expect="fleet")
                rows = walk.matches_service(page, "past", width, ops, "", args.past)
                walk.check("past", width, "summary-day is the chosen day",
                           page.text_content('[data-testid="summary-day"]') == str(args.past))
                walk.check("past", width, "past view marked", page.is_visible(".badge.past"))
                walk.check("past", width, "rows shown", rows > 0, rows)
                walk.shot(page, "past", width)

                walk.choose(page, "wren")
                walk.matches_service(page, "past-filtered", width, ops, "wren", args.past)
                walk.shot(page, "past-filtered", width)
                walk.choose(page, "")

                asked = []
                page.on("request", lambda r: asked.append(r.url))
                page.fill('[data-testid="dashboard-as-of"]', "1.5")
                page.press('[data-testid="dashboard-as-of"]', "Enter")
                page.wait_for_selector("#as-of-error", state="visible")
                snap = page.evaluate(READ_PAGE)
                walk.check("past-invalid", width, "field error shown and aria-invalid set",
                           bool(snap["as_of_error"]) and snap["as_of_invalid"] == "true", snap["as_of_error"])
                walk.check("past-invalid", width, "nothing read for an invalid day", not asked, asked[:3])
                walk.check("past-invalid", width, "the last view stays",
                           snap["summary"]["summary-day"]["text"] == str(args.past))
                walk.shot(page, "past-invalid", width)

                late = report["later_day"] + 1
                walk.set_day(page, str(late), expect="error")
                snap = walk.no_fleet(page, "past-too-late", width)
                walk.check("past-too-late", width, "dashboard-error stays hidden", not snap["error_visible"])
                walk.check("past-too-late", width, "the alert names the day",
                           f"Day {late} cannot be read" in (snap["problem"] or ""), snap["problem"])
                walk.shot(page, "past-too-late", width)

                walk.set_day(page, str(args.past), expect="fleet")
                walk.check("known", width, "known is enabled once an as-of day is set",
                           page.is_enabled('[data-testid="dashboard-known"]'))
                page.fill('[data-testid="dashboard-known"]', str(args.known))
                page.press('[data-testid="dashboard-known"]', "Enter")
                walk.settle(page, "fleet")
                page.wait_for_function(f"() => document.getElementById('asof').textContent.includes('known on day {args.known}')")
                walk.matches_service(page, "known", width, ops, "", args.past, args.known)
                walk.check("known", width, "summary-day is the as-of day",
                           page.text_content('[data-testid="summary-day"]') == str(args.past))
                walk.shot(page, "known", width)

                asked.clear()
                page.fill('[data-testid="dashboard-known"]', str(args.past - 1))
                page.press('[data-testid="dashboard-known"]', "Enter")
                page.wait_for_selector("#known-error", state="visible")
                invalid = page.get_attribute('[data-testid="dashboard-known"]', "aria-invalid")
                walk.check("known-invalid", width, "a known day before the as-of day: field error and aria-invalid",
                           invalid == "true", invalid)
                walk.check("known-invalid", width, "nothing read", not asked, asked[:3])
                walk.shot(page, "known-invalid", width)

                too_late = report["later_day"] + 1
                page.fill('[data-testid="dashboard-known"]', str(too_late))
                page.press('[data-testid="dashboard-known"]', "Enter")
                walk.settle(page, "error")
                snap = walk.no_fleet(page, "known-too-late", width)
                walk.check("known-too-late", width, "dashboard-error stays hidden", not snap["error_visible"])
                walk.check("known-too-late", width, "the alert names both days",
                           f"as known on day {too_late} cannot be read" in (snap["problem"] or ""), snap["problem"])
                walk.shot(page, "known-too-late", width)

                page.click('[data-testid="dashboard-as-of-today"]')
                walk.settle(page, "fleet")
                walk.check("today", width, "as-of field cleared",
                           page.input_value('[data-testid="dashboard-as-of"]') == "")
                walk.check("today", width, "known cleared and disabled",
                           page.input_value('[data-testid="dashboard-known"]') == "" and
                           page.is_disabled('[data-testid="dashboard-known"]'))
                walk.matches_service(page, "today", width, ops, "")
                walk.check("today", width, "shows the latest day",
                           page.text_content('[data-testid="summary-day"]') == str(report["later_day"]))
                walk.check("today", width, "no past badge", not page.is_visible(".badge.past"))
                walk.shot(page, "today", width)
                walk.close_page(page, "past", width)
            browser.close()
    except Exception as error:  # pylint: disable=broad-except
        walk.check("walk", None, "walk completed", False, f"{type(error).__name__}: {error}"[:2000])

    failed = [c for c in walk.checks if not c["ok"]]
    report["accepted_rows_seen"] = walk.accepted_seen
    report.update({"ok": not failed, "checks": len(walk.checks), "failed": failed[:40],
                   "shots": walk.shots, "all_checks": walk.checks})
    (out / "walk.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "checks", "day") if k in report}
                     | {"failed": failed[:10], "shots": len(walk.shots)}))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
