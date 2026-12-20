"""The API's behaviour, independent of HTTP transport.

`Service.handle` runs one request start to finish without yielding: checks in the order of §4,
then the mutation, then the response. The caller (main.py) awaits `journal.wait()` before
sending the response, so nothing is ever answered that is not on disk.
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import hmac
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, NamedTuple
from urllib.parse import parse_qs

import orjson

from . import validate as v
from .errors import ApiError, conflict, invalid, not_found
from .journal import Journal
from .jsonio import canonical, decoders, encode, parse_json, paused_gc, response_text
from . import history, replies
from .formats import FORMAT_VERSION, upgrade_state
from .model import FORMAT, State
from .replies import Replies
from .planning import MakePlan, make_plan, warm_caches

log = logging.getLogger("exposure")

Result = tuple[int, Any]          # status, JSON body (None for 204)


class PendingPlan(NamedTuple):
    """A plan request that passed every check and still has to be computed."""
    caller: str
    key: str
    path: str
    parsed: Any
    day: int
    slots: int

class Page(NamedTuple):
    """A response that is not JSON: its bytes and its headers."""
    body: bytes
    headers: list[tuple[bytes, bytes]]


FEED, SCANNER, OPS, TEAM = "feed", "scanner", "ops", "team"

READ_WAIT = 0.25     # seconds a read waits for a plan in progress before it runs alongside

DASHBOARD_FILE = Path(__file__).with_name("dashboard.html")
DASHBOARD_HEADERS = [
    (b"content-type", b"text/html; charset=utf-8"),
    (b"content-security-policy", b"default-src 'none'; script-src 'unsafe-inline'; "
     b"style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
     b"form-action 'none'; frame-ancestors 'none'"),
    (b"cache-control", b"no-store"),
]

# R-9: a fixed key, so any instance of this service accepts another instance's export and
# nothing else. It guards against foreign or edited documents, not against an attacker.
EXPORT_KEY = b"exposure-state-export/v1"

LATE = 14            # stage 4: how many days before the highest accepted day a scan may be


def role_of(caller: str) -> str:
    return TEAM if caller.startswith("team:") else caller


class Route:  # pylint: disable=too-few-public-methods
    def __init__(self, method: str, pattern: str, roles: tuple[str, ...] | None, name: str):
        self.method, self.regex, self.roles, self.name = method, re.compile(pattern), roles, name


ROUTES = [
    Route("GET", r"/health", None, "health"),
    Route("GET", r"/dashboard", None, "dashboard"),
    Route("POST", r"/_test/reset", None, "reset"),
    Route("GET", r"/_test/export", None, "export"),
    Route("POST", r"/_test/import", None, "import_"),
    Route("POST", r"/tokens", (OPS,), "post_token"),
    Route("POST", r"/releases", (FEED,), "post_release"),
    Route("POST", r"/yanks", (FEED,), "post_yank"),
    Route("POST", r"/advisories", (FEED,), "post_advisory"),
    Route("POST", r"/advisories/([^/]+)/exploited", (FEED,), "post_exploited"),
    Route("POST", r"/advisories/([^/]+)/amendments", (FEED,), "post_amendment"),
    Route("POST", r"/advisories/([^/]+)/withdrawal", (FEED,), "post_withdrawal"),
    Route("GET", r"/advisories/([^/]+)", (OPS,), "get_advisory"),
    Route("POST", r"/deployments/([^/]+)/scans", (SCANNER,), "post_scan"),
    Route("POST", r"/deployments/([^/]+)/changes", (OPS,), "post_change"),
    Route("GET", r"/deployments/([^/]+)", (OPS, TEAM), "get_deployment"),
    Route("POST", r"/freezes", (OPS, TEAM), "post_freeze"),
    Route("POST", r"/acceptances", (OPS, TEAM), "post_acceptance"),
    Route("GET", r"/exposures", (OPS, TEAM), "get_exposures"),
    Route("POST", r"/plans", (OPS,), "post_plan"),
    Route("GET", r"/summary", (OPS,), "get_summary"),
]


class Service:
    def __init__(self, journal: Journal, planner: MakePlan | None, policy: str):
        self.journal = journal
        self.planner = planner
        self.policy = policy
        self.state = journal.recover()
        self._summary: tuple[int, dict] | None = None
        self._export: tuple[int, bytes] | None = None
        self._planning: asyncio.Future | None = None
        self._dashboard = _read_dashboard()
        self._rehearse()
        gc.freeze()

    # --- entry point -----------------------------------------------------------------

    def handle(self, method: str, path: str, query: str, headers: dict[str, str],
               raw: bytes) -> Result:
        try:
            return self._dispatch(method, path, query, headers, raw)
        except ApiError as error:
            return error.status, error.body()
        except v.ValidationError as error:
            return 422, invalid(str(error)).body()

    def _dispatch(self, method, path, query, headers, raw) -> Result:  # pylint: disable=too-many-arguments,too-many-positional-arguments
        matched = [(r, r.regex.fullmatch(path)) for r in ROUTES]
        matched = [(r, m) for r, m in matched if m]
        if not matched:
            raise not_found("no such resource")
        found = [(r, m) for r, m in matched if r.method == method]
        if not found:
            raise ApiError(405, "method_not_allowed", f"{method} is not allowed here")
        route, match = found[0]
        handler = getattr(self, route.name)
        if route.roles is None:
            return handler(raw) if method == "POST" else handler()
        caller = self._caller(headers)
        if role_of(caller) not in route.roles:
            raise ApiError(403, "forbidden", "this caller may not make this call")
        ids = match.groups()
        if method == "GET":
            return handler(caller, *ids, query=query)
        return handler(caller, *ids, raw=raw, key=headers.get("idempotency-key"), path=path)

    def _caller(self, headers: dict[str, str]) -> str:
        value = headers.get("authorization", "")
        scheme, _, token = value.partition(" ")
        caller = self.state.tokens.get(token) if scheme.lower() == "bearer" and token else None
        if caller is None:
            raise ApiError(401, "unauthenticated", "missing or unknown token")
        return caller

    # --- the state-changing pipeline (§4 order, §12) ----------------------------------

    def _commit(self, mutation: dict) -> None:
        self.state.apply(mutation)
        self.journal.append(mutation)

    def _mutate(self, caller: str, key: str | None, path: str, parsed: Any, day: int,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                execute: Callable[[], Result], earliest: int | None = None) -> Result:
        """Steps 5-7 of the §4 order for a valid body: repeated key, stale_time (a `day`
        before `earliest`, by default the highest accepted day), then the request's own state
        checks and change (`execute`). `parsed` is the body as sent."""
        key = v.idempotency_key(key)
        canon = canonical(parsed)
        first = self.state.idem.get((caller, key))
        if first is not None:
            if first["path"] == path and first["body"] == canon:
                return first["status"], first["raw"].encode("utf-8")      # as first sent
            raise conflict("idempotency_key_reuse", "this key was used for another request")
        earliest = self.state.highest_day if earliest is None else earliest
        if day < earliest:
            status, response = 409, conflict(
                "stale_time", f"day {day} is before day {earliest}").body()
        else:
            try:
                status, response = execute()
            except ApiError as error:
                status, response = error.status, error.body()
        self._commit({"t": "idem", "caller": caller, "key": key, "path": path, "body": canon,
                      "status": status, "raw": response_text(response)})
        return status, response

    def _deployment(self, caller: str, deployment_id: str) -> str:
        row = self.state.deployments.get(deployment_id)
        if row is None or (role_of(caller) == TEAM and caller != f"team:{row['team_id']}"):
            raise not_found(f"no deployment {deployment_id}")
        return deployment_id

    def _advisory(self, advisory_id: str) -> str:
        if advisory_id not in self.state.advisories:
            raise not_found(f"no advisory {advisory_id}")
        return advisory_id

    # --- test endpoints (§4, §13) -----------------------------------------------------

    def health(self) -> Result:
        return 200, {"status": "ok"}

    def dashboard(self) -> Result:
        """The operations page (R2-8): one self-contained file, read at start-up."""
        if self._dashboard is None:
            raise not_found("the dashboard is not part of this build")
        return 200, Page(self._dashboard, DASHBOARD_HEADERS)

    def reset(self, raw: bytes) -> Result:
        body = v.reset(parse_json(raw))
        state = State()
        state.apply({"t": "reset", "body": body})
        self._replace(state)
        return 204, None

    def export(self) -> Result:
        """The state as signed bytes (R-9), built once per state change."""
        if self._export is None or self._export[0] != self.state.seq:
            with paused_gc():
                encoded = encode(self.state.dump())
            self._export = (self.state.seq, b"".join((
                b'{"format":"%s","signature":"%s","state":' % (
                    FORMAT.encode(), _sign(FORMAT_VERSION, encoded).encode()),
                encoded, b',"version":%d}' % FORMAT_VERSION)))
        return 200, self._export[1]

    def import_(self, raw: bytes) -> Result:
        if not self._import_as_exported(raw):
            with paused_gc(keep=True):
                state, encoded = _verified(raw)
            self._replace(state, encoded)
        return 204, None

    def _import_as_exported(self, raw: bytes) -> bool:
        """Import `raw` when it is a current export byte for byte, as `export` wrote it (the
        usual case): its state bytes are then the canonical encoding the signature covers,
        so nothing is re-encoded, the completed responses are kept unparsed until a request
        needs them (`replies`), and the signature check and the snapshot write run in worker
        threads (both release the GIL) while this thread parses. False, with nothing changed,
        for anything else; `_verified` then decides."""
        framed = _framed(raw)
        if framed is None:
            return False
        signature, low, high = framed
        encoded = memoryview(raw)[low:high]
        with ThreadPoolExecutor(2) as pool:
            signed = pool.submit(_sign, FORMAT_VERSION, encoded)
            staged = pool.submit(self.journal.stage, encoded)
            try:
                parts = replies.split(raw, low, high)   # the replies stay bytes until used
                with paused_gc(keep=True):
                    if parts is None:
                        body, kept = orjson.loads(encoded), None
                    else:
                        body, kept = orjson.loads(parts[0]), Replies(raw=parts[1])
                    state = State.load(body, kept) if _exact(body) else None
            except (KeyError, TypeError, ValueError, AttributeError, IndexError):
                state = None
            valid = hmac.compare_digest(signature, signed.result())
            path, generation = staged.result()
        if state is None or not valid:
            path.unlink(missing_ok=True)
            return False
        self._replace(state, staged=(path, generation))
        self._export = (state.seq, raw)        # what `export` would build: these very bytes
        return True

    def _replace(self, state: State, encoded: bytes | None = None,
                 staged: tuple[Path, int] | None = None) -> None:
        """Make `state` the whole state, durably (reset and import)."""
        _retire(self.state)
        self.state = state
        self._summary = None
        self._export = None
        self.journal.compact(state, encoded, staged)
        self._rehearse()
        gc.freeze()          # the long-lived state is not scanned by every later collection

    # --- tokens (§5) ------------------------------------------------------------------

    def post_token(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        parsed = parse_json(raw)
        body = v.tokens(parsed)

        def execute() -> Result:
            if "team_id" in body:
                if body["team_id"] not in self.state.teams:
                    raise not_found(f"no team {body['team_id']}")
                holder, named = f"team:{body['team_id']}", {"team_id": body["team_id"]}
            else:
                holder, named = body["role"], {"role": body["role"]}
            if body["token"] in self.state.ever_tokens:
                raise conflict("token_taken", "this token is or was held")
            self._commit({"t": "token", "caller": holder, "token": body["token"],
                          "day": body["day"]})
            return 200, {"token": {**named, "day": body["day"]}}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    # --- releases and advisories (§6, §7) ---------------------------------------------

    def post_release(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        parsed = parse_json(raw)
        body = v.release(parsed)

        def execute() -> Result:
            if self.state.release_of((body["ecosystem"], body["package"]), body["version"]):
                raise conflict("already_released", "this version is already released")
            release = {"ecosystem": body["ecosystem"], "package": body["package"],
                       "version": body["version"], "day": body["day"],
                       "requires": body["requires"]}
            self._commit({"t": "release", **release})
            return 201, {"release": release}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_yank(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        parsed = parse_json(raw)
        body = v.yank(parsed)

        def execute() -> Result:
            package = (body["ecosystem"], body["package"])
            released = self.state.release_of(package, body["version"])
            if released is None:
                raise conflict("unknown_release",
                               f"{body['ecosystem']} {body['package']} {body['version']} "
                               "is not released")
            if self.state.is_yanked(package, released):
                raise conflict("already_yanked", "this release is already yanked")
            yank = {"ecosystem": body["ecosystem"], "package": body["package"],
                    "version": released, "day": body["day"]}
            self._commit({"t": "yank", **yank})
            return 200, {"yank": yank}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_advisory(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        parsed = parse_json(raw)
        body = v.advisory(parsed)

        def execute() -> Result:
            if body["advisory_id"] in self.state.advisories:
                raise conflict("already_exists", "this advisory is already published")
            self._commit({"t": "advisory", **body})
            return 201, {"advisory": self.state.advisory_view(body["advisory_id"])}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_exploited(self, caller: str, advisory_id: str, *, raw: bytes, key: str | None,
                       path: str) -> Result:
        self._advisory(advisory_id)
        parsed = parse_json(raw)
        body = v.exploited(parsed)

        def execute() -> Result:
            advisory = self._live_advisory(advisory_id)
            if advisory["exploited_day"] is not None:
                raise conflict("already_exploited", "this advisory is already flagged")
            flag = {"t": "exploited", "advisory_id": advisory_id, "day": body["day"]}
            if body.get("since") is not None:
                if body["since"] < advisory["published_day"]:
                    raise conflict("before_publication",
                                   f"since is before day {advisory['published_day']}, when "
                                   "the advisory was published")
                flag["since"] = body["since"]
            self._commit(flag)
            return 200, {"advisory": self.state.advisory_view(advisory_id)}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_amendment(self, caller: str, advisory_id: str, *, raw: bytes, key: str | None,
                       path: str) -> Result:
        """Stage 4: new `ranges` and/or `severity` from `day` on."""
        self._advisory(advisory_id)
        parsed = parse_json(raw)
        body = v.amendment(parsed, self.state.advisories[advisory_id]["ecosystem"])

        def execute() -> Result:
            self._live_advisory(advisory_id)
            self._commit({"t": "amend", "advisory_id": advisory_id, **body})
            return 200, {"advisory": self.state.advisory_view(advisory_id)}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_withdrawal(self, caller: str, advisory_id: str, *, raw: bytes, key: str | None,
                        path: str) -> Result:
        """Stage 4: from `day` on the advisory exposes nothing."""
        self._advisory(advisory_id)
        parsed = parse_json(raw)
        body = v.withdrawal(parsed)

        def execute() -> Result:
            self._live_advisory(advisory_id)
            self._commit({"t": "withdraw", "advisory_id": advisory_id, "day": body["day"]})
            return 200, {"advisory": self.state.advisory_view(advisory_id)}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def _live_advisory(self, advisory_id: str) -> dict:
        advisory = self.state.advisories[advisory_id]
        if advisory["withdrawn_day"] is not None:
            raise conflict("withdrawn", f"advisory {advisory_id} was withdrawn on day "
                           f"{advisory['withdrawn_day']}")
        return advisory

    def get_advisory(self, caller: str, advisory_id: str, *, query: str) -> Result:
        del caller, query
        return 200, {"advisory": self.state.advisory_view(self._advisory(advisory_id))}

    # --- deployments (§8) -------------------------------------------------------------

    def post_scan(self, caller: str, deployment_id: str, *, raw: bytes, key: str | None,
                  path: str) -> Result:
        self._deployment(caller, deployment_id)
        parsed = parse_json(raw)
        body = v.scan(parsed)

        def execute() -> Result:
            for item in body["packages"]:
                if self.state.release_of((item["ecosystem"], item["package"]),
                                         item["version"]) is None:
                    raise conflict("unknown_release", f"{item['ecosystem']} {item['package']} "
                                   f"{item['version']} is not released")
            self._commit({"t": "scan", "deployment_id": deployment_id, "day": body["day"],
                          "packages": [[p["ecosystem"], p["package"], p["version"]]
                                       for p in body["packages"]]})
            return 200, {"deployment": self.state.deployment_view(deployment_id)}
        earliest = max(self.state.highest_day - LATE, self.state.known_from)
        return self._mutate(caller, key, path, parsed, body["day"], execute, earliest)

    def post_change(self, caller: str, deployment_id: str, *, raw: bytes, key: str | None,
                    path: str) -> Result:
        self._deployment(caller, deployment_id)
        parsed = parse_json(raw)
        body = v.change(parsed)

        def execute() -> Result:
            self._commit({"t": "change", "deployment_id": deployment_id, **body})
            return 200, {"deployment": self.state.deployment_view(deployment_id)}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_freeze(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        """R2-6: the deployment is named in the body, so it is a state check, after the key
        and stale_time, and its 404 is kept for retries."""
        parsed = parse_json(raw)
        body = v.freeze(parsed)

        def execute() -> Result:
            self._deployment(caller, body["deployment_id"])
            freeze = {"deployment_id": body["deployment_id"], "from": body["from"],
                      "until": body["until"], "day": body["day"]}
            self._commit({"t": "freeze", **freeze})
            return 201, {"freeze": freeze}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def post_acceptance(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        """Stage 4 "Accepted risk": the deployment is named in the body, so, as for a freeze
        (R2-6), its 404 is a state check, after the key and stale_time."""
        parsed = parse_json(raw)
        body = v.acceptance(parsed)

        def execute() -> Result:
            deployment_id = self._deployment(caller, body["deployment_id"])
            if body["advisory_id"] not in self.state.open[deployment_id]:
                raise conflict("not_exposed", f"deployment {deployment_id} has no open "
                               f"exposure to {body['advisory_id']}")
            self._commit({"t": "accept", "deployment_id": deployment_id,
                          "advisory_id": body["advisory_id"], "until": body["until"],
                          "day": body["day"]})
            return 201, {"acceptance": {"deployment_id": deployment_id,
                                        "advisory_id": body["advisory_id"],
                                        "from": body["day"], "until": body["until"]}}
        return self._mutate(caller, key, path, parsed, body["day"], execute)

    def get_deployment(self, caller: str, deployment_id: str, *, query: str) -> Result:
        self._deployment(caller, deployment_id)
        day = self._as_of(v.as_of_query(parse_qs(query, keep_blank_values=True))["as_of"])
        if day is None:
            return 200, {"deployment": self.state.deployment_view(deployment_id)}
        return 200, {"deployment": history.deployment_at(self.state, deployment_id, day)}

    def _as_of(self, day: int | None) -> int | None:
        """A valid `as_of` (stage 3, "Reading the past"), or None when absent: a day from the
        first one this service knows the end of to the highest accepted day; else 422."""
        if day is not None and not self.state.history_from <= day <= self.state.highest_day:
            raise invalid(f"as_of must be a day from {self.state.history_from} to "
                          f"{self.state.highest_day}")
        return day

    def _known(self, day: int | None, known: int | None) -> int | None:
        """A valid `known` (stage 4, "Reading what was known"), checked after `as_of`: with
        `as_of`, a day from it (and from the first day this service knows what it knew) to the
        highest accepted day; None when absent or the highest accepted day (what is known
        now); else 422."""
        if known is None:
            return None
        if day is None:
            raise invalid("known needs as_of")
        if not max(day, self.state.known_from) <= known <= self.state.highest_day:
            raise invalid(f"known must be a day from {max(day, self.state.known_from)} to "
                          f"{self.state.highest_day}")
        return None if known == self.state.highest_day else known

    # --- exposures and summary (§9, §11) ----------------------------------------------

    def get_exposures(self, caller: str, *, query: str) -> Result:
        q = v.exposures_query(parse_qs(query, keep_blank_values=True))
        day = self._as_of(q["as_of"])
        known = self._known(day, q["known"])
        if q["deployment_id"] is not None:
            deployments = [self._deployment(caller, q["deployment_id"])]
        elif role_of(caller) == TEAM:
            team = caller[len("team:"):]
            deployments = [d for d in self.state.deployment_order
                           if self.state.deployments[d]["team_id"] == team]
        else:
            deployments = self.state.deployment_order
        if day is None or day == self.state.highest_day:
            rows, more = self.state.list_exposures(deployments, q["after"], q["limit"],
                                                   q["ecosystem"])
        else:
            rows, more = history.list_exposures(self.state, deployments, q["after"], q["limit"],
                                                q["ecosystem"], day, known)
        return 200, {"exposures": rows, "has_more": more}

    def get_summary(self, caller: str, *, query: str) -> Result:
        del caller
        q = v.summary_query(parse_qs(query, keep_blank_values=True))
        day = self._as_of(q["as_of"])
        known = self._known(day, q["known"])
        if day is not None and day != self.state.highest_day:
            return 200, history.summary(self.state, day, known)
        if self._summary is None or self._summary[0] != self.state.seq:
            self._summary = (self.state.seq, self.state.summary())
        return 200, dict(self._summary[1])

    # --- plans (§10) ------------------------------------------------------------------

    def post_plan(self, caller: str, *, raw: bytes, key: str | None, path: str) -> Result:
        parsed = parse_json(raw)
        body = v.plan(parsed)
        key = v.idempotency_key(key)
        day, slots = body["day"], body["slots"]
        if (caller, key) not in self.state.idem and day >= self.state.highest_day \
                and day not in self.state.plans:
            return 0, PendingPlan(caller, key, path, parsed, day, slots)    # see handle_async
        return self._mutate(caller, key, path, parsed, day,
                            lambda: self._commit_plan(day, slots, []))

    def _commit_plan(self, day: int, slots: int, upgrades: list) -> Result:
        if day in self.state.plans:
            raise conflict("already_planned", f"day {day} already has a plan")
        self._commit({"t": "plan", "day": day, "slots": slots,
                      "upgrades": [list(u) for u in upgrades]})
        gc.freeze()          # once a day: what the day added is not rescanned by later GCs
        return 201, {"plan": {"day": day, "slots": slots, "upgrades": [
            {"deployment_id": d, "ecosystem": e, "package": p, "version": ver}
            for d, e, p, ver in upgrades]}}

    def _rehearse(self) -> None:
        """Warm what the first plan touches (version caches, the planner's own caches and code
        paths) with a plan that is computed and thrown away, so the first real plan after a
        start, reset or import costs what later ones do. Nothing is committed."""
        warm_caches(self.state)
        try:
            make_plan(self.state, self.state.highest_day, 1, self.planner, self.policy)
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("rehearsal plan failed")

    # --- planning off the event loop --------------------------------------------------

    async def handle_async(self, method: str, path: str, query: str,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                           headers: dict[str, str], raw: bytes) -> Result:
        """`handle`, except that a plan is computed in a worker thread. While it runs, every
        other request that may change state waits, so the plan sees one state and nothing
        interleaves with its commit. A read waits too, but for READ_WAIT at most, then goes
        on alongside it (the planner only reads the state): the plan thread needs the GIL,
        and a loop kept busy with reads would halve its share and so double its time."""
        if method != "GET":
            while self._planning is not None:
                await asyncio.shield(self._planning)
        elif self._planning is not None:
            await asyncio.wait((self._planning,), timeout=READ_WAIT)
        status, payload = self.handle(method, path, query, headers, raw)
        if not isinstance(payload, PendingPlan):
            return status, payload
        self._planning = asyncio.get_running_loop().create_future()
        try:
            upgrades = await asyncio.to_thread(make_plan, self.state, payload.day,
                                               payload.slots, self.planner, self.policy)
        finally:
            planning, self._planning = self._planning, None
            planning.set_result(None)
        try:              # no await from here on: the commit follows the plan directly
            result = self._mutate(payload.caller, payload.key, payload.path, payload.parsed,
                                  payload.day,
                                  lambda: self._commit_plan(payload.day, payload.slots, upgrades))
        except ApiError as error:
            return error.status, error.body()
        self.journal.write_now()
        return result


def _sign(version: int, encoded: bytes | memoryview) -> str:
    """The R-9 signature of an export: HMAC-SHA256 over its format, version and the canonical
    bytes of its state (`encode`), so key order and whitespace may change in transit."""
    mac = hmac.new(EXPORT_KEY, b"%s/%d\n" % (FORMAT.encode(), version), hashlib.sha256)
    mac.update(encoded)
    return "hmac-sha256:" + mac.hexdigest()


_HEAD = b'{"format":"%s","signature":"' % FORMAT.encode()
_SIGNATURE = len("hmac-sha256:") + 64
_STATE = b'","state":'
_TAIL = b',"version":%d}' % FORMAT_VERSION


def _framed(raw: bytes) -> tuple[str, int, int] | None:
    """The signature of `raw` and where its state's bytes start and stop, when it is laid
    out exactly as `export` lays out a current document; None otherwise."""
    start = len(_HEAD) + _SIGNATURE + len(_STATE)
    if len(raw) <= start + len(_TAIL) or not raw.startswith(_HEAD) \
            or not raw.endswith(_TAIL) or raw[start - len(_STATE):start] != _STATE:
        return None
    try:
        signature = raw[len(_HEAD):start - len(_STATE)].decode("ascii")
    except UnicodeDecodeError:
        return None
    return signature, start, len(raw) - len(_TAIL)


def _exact(body: Any) -> bool:
    """Whether orjson read every integer of a state exactly. It reads an integer beyond 64
    bits as a float. The only integers in a state that are not bounded by the validation are
    days: every request's `day` is at most `highest_day` (§3), and a freeze's `from` and
    `until` are free. So these are the ones to look at."""
    if not isinstance(body, dict) or type(body.get("highest_day")) is not int:
        return False
    return all(type(f[name]) is int for f in body.get("freezes", ()) for name in ("from", "until"))


def _retire(state: State) -> None:
    """Free a replaced state on the event loop's next turn, after the response that replaced
    it has gone out: a full state is millions of objects, and freeing them is not free."""
    try:
        asyncio.get_running_loop().call_soon(_drop, [state])
    except RuntimeError:          # no event loop (a direct call): freed when unreferenced
        pass


def _drop(box: list) -> None:
    box.clear()


def _read_dashboard() -> bytes | None:
    try:
        return DASHBOARD_FILE.read_bytes()
    except FileNotFoundError:
        log.warning("%s is missing: GET /dashboard is 404", DASHBOARD_FILE.name)
        return None


def _verified(raw: bytes) -> tuple[State, bytes]:
    """The state of a document this service exported, now or as stage 1, 2 or 3 (format
    versions 1 to 3, R2-7, R3-8, stage 4 "Upgrades"), and the canonical bytes of its state in
    the current version; 422 for
    anything else. orjson first; the standard library when orjson could not read it exactly
    (an integer beyond 64 bits comes back from orjson as a float, and the signature fails)."""
    for loads in decoders():
        try:
            doc = loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(doc, dict) or set(doc) != {"format", "version", "state", "signature"} \
                or doc["format"] != FORMAT or type(doc["version"]) is not int \
                or doc["version"] not in (1, 2, 3, FORMAT_VERSION) \
                or not isinstance(doc["signature"], str):
            raise invalid("not a document this service exported")
        encoded = encode(doc["state"])
        if not hmac.compare_digest(doc["signature"], _sign(doc["version"], encoded)):
            continue
        try:
            body = upgrade_state(doc["version"], doc["state"])
            if body is not doc["state"]:
                encoded = encode(body)
            state = State.load(body)
            # A current document is this service's own dump (its signature says so); an
            # upgraded one must come out of the upgrade exactly as this version dumps it.
            same = body is doc["state"] or encode(state.dump()) == encoded
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
            raise invalid(f"not a document this service exported: {error}") from None
        if same:
            return state, encoded
        break
    raise invalid("not a document this service exported")
