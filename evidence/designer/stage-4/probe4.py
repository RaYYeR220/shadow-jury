"""In-network probe for the Exposure service at stage 3 (WI-21; R1.13-R1.17, R1.52, R3.15-R3.19, R3.24).

Runs inside df-harness-runner:latest on the service's Docker network, with the
instruments mounted at /instruments and a work directory at /work. It is driven
by netcheck.py on the host:

    probe.py health --base URL                 time from probe start to first healthy /health
    probe.py play --base URL --seed N --kill-day D
        play a largest-size world_4 quarter of --profile (revisions, late scans and flags, acceptances, failed upgrades) to day D, with
        world_4.audit (which also reads the past, and as known on earlier days) at each step, run 50-in-flight bursts that
        mix as_of reads with today's reads,
        ask the host for a SIGKILL restart (/work/kill-now -> /work/restarted),
        then check that every acknowledged response and idempotent replay
        survived, and play the quarter to its end.

Every result goes to /work/<phase>.json.
"""

import argparse
import json
import pathlib
import sys
import threading
import time

import httpx

sys.path.insert(0, "/instruments")
import world_4  # noqa: E402  (mounted at run time)

WORK = pathlib.Path("/work")
IN_FLIGHT = 50
LIMIT_S = 1.0


def wait_healthy(base: str, budget_s: float) -> float:
    """Seconds until GET /health answers 200; raises after ``budget_s``."""
    started = time.monotonic()
    while time.monotonic() - started < budget_s:
        try:
            if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                return time.monotonic() - started
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    raise RuntimeError(f"/health not 200 within {budget_s} s")


def write(name: str, data: dict) -> None:
    (WORK / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


# --- bursts -----------------------------------------------------------------


def burst(base: str, requests: list) -> list:
    """Send ``requests`` (one per thread) at once; all are in flight together.

    Each request is ``(method, path, token, body_or_params, key)``. Returns
    ``[(request, status, json, seconds)]`` in the same order.
    """
    results = [None] * len(requests)
    barrier = threading.Barrier(len(requests))
    clients = [httpx.Client(base_url=base, timeout=5.0) for _ in requests]

    def run(i: int) -> None:
        method, path, token, payload, key = requests[i]
        headers = {"Authorization": f"Bearer {token}"}
        if key is not None:
            headers["Idempotency-Key"] = key
        barrier.wait()
        started = time.monotonic()
        if method == "GET":
            resp = clients[i].get(path, params=payload, headers=headers)
        else:
            resp = clients[i].post(path, json=payload, headers=headers)
        elapsed = time.monotonic() - started
        results[i] = (requests[i], resp.status_code, resp.json() if resp.content else None, elapsed)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(requests))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for client in clients:
        client.close()
    return results


def mixed_round(world, round_no: int) -> list:
    """50 requests: ops and team reads of every kind plus fresh feed releases."""
    deployments = sorted(world.deployments)
    advisories = sorted(world.advisories) or [None]
    requests = []
    for i in range(IN_FLIGHT):
        kind = i % 5
        deployment_id = deployments[(round_no * IN_FLIGHT + i) % len(deployments)]
        team_token = world.team_tokens[world.deployments[deployment_id]["team_id"]]
        past = {"as_of": (round_no * 7 + i) % (world.accepted + 1)} if i % 2 else {}   # R3.14: reads of the past
        if i % 4 == 3:
            past["known"] = past["as_of"] + (world.accepted - past["as_of"]) // 2       # R4-6: as known then
        if kind == 0:
            eco = ("", "plain", "wren", "heron", "crane")[(round_no + i) % 5]
            requests.append(("GET", "/exposures", world.ops, {"limit": 500, **({"ecosystem": eco} if eco else {}),
                                                              **past}, None))
        elif kind == 1:
            requests.append(("GET", "/summary", world.ops, past, None))
        elif kind == 2:
            requests.append(("GET", f"/deployments/{deployment_id}", team_token, past, None))
        elif kind == 3 and advisories[0] is not None:
            advisory_id = advisories[(round_no * IN_FLIGHT + i) % len(advisories)]
            requests.append(("GET", f"/advisories/{advisory_id}", world.ops, {}, None))
        elif kind == 3:
            requests.append(("GET", "/exposures", team_token, {"deployment_id": deployment_id}, None))
        else:
            body = {"ecosystem": "heron", "package": "designer-probe", "version": f"{round_no}.{i}",
                    "day": world.accepted}
            requests.append(("POST", "/releases", world.feed, body, f"designer-r{round_no}-{i}"))
    return requests


def same_key_round(world, version: str) -> list:
    """50 copies of one release with one key, all in flight together."""
    body = {"ecosystem": "crane", "package": "designer-probe", "version": version, "day": world.accepted}
    return [("POST", "/releases", world.feed, body, f"designer-dup-{version}")] * IN_FLIGHT


def check_burst(results: list, label: str, problems: list) -> dict:
    slowest = max(r[3] for r in results)
    bad = [(r[0][0], r[0][1], r[1]) for r in results if r[1] not in (200, 201)]
    if slowest >= LIMIT_S:
        problems.append(f"{label}: slowest {slowest:.3f} s")
    if bad:
        problems.append(f"{label}: unexpected statuses {bad[:5]}")
    return {"label": label, "requests": len(results), "slowest_s": round(slowest, 3),
            "statuses": sorted({r[1] for r in results})}


def run_bursts(world, base: str, tag: int, problems: list) -> tuple:
    """Five mixed rounds and one same-key round; returns (summaries, acknowledged POSTs)."""
    summaries, acknowledged = [], []
    for round_no in range(5):
        results = burst(base, mixed_round(world, tag * 10 + round_no))
        summaries.append(check_burst(results, f"mixed round {tag}.{round_no}", problems))
        acknowledged += [r for r in results if r[0][0] == "POST"]
    version = f"{tag}.999.0"
    results = burst(base, same_key_round(world, version))
    summaries.append(check_burst(results, f"same-key round {tag}", problems))
    answers = {json.dumps([r[1], r[2]], sort_keys=True) for r in results}
    if len(answers) != 1 or results[0][1] != 201:
        problems.append(f"same-key round {tag}: {len(answers)} distinct answers, first {results[0][1]}")
    fresh = httpx.post(f"{base}/releases", json=results[0][0][3], timeout=LIMIT_S, headers={
        "Authorization": f"Bearer {world.feed}", "Idempotency-Key": f"designer-dup-check-{version}"})
    if fresh.status_code != 409:
        problems.append(f"same-key round {tag}: a second key for the same release answered "
                        f"{fresh.status_code}, want 409 already_released (only one release made)")
    acknowledged.append(results[0])
    return summaries, acknowledged


def replay(base: str, acknowledged: list, problems: list) -> int:
    """Send every acknowledged POST again with its key; the answer must be the first one."""
    with httpx.Client(base_url=base, timeout=LIMIT_S) as client:
        for (method, path, token, body, key), status, answer, _ in acknowledged:
            resp = client.post(path, json=body, headers={
                "Authorization": f"Bearer {token}", "Idempotency-Key": key})
            if (resp.status_code, resp.json()) != (status, answer):
                problems.append(f"replay {path} key {key}: {resp.status_code} {resp.text[:120]} "
                                f"!= first {status} {answer}")
    return len(acknowledged)


# --- phases -----------------------------------------------------------------


def phase_health(args) -> int:
    seconds = wait_healthy(args.base, 90)
    write("health", {"start_to_healthy_s": round(seconds, 3), "limit_s": 60, "ok": seconds < 60})
    print(f"healthy after {seconds:.2f} s")
    return 0 if seconds < 60 else 1


def play_to(world, day: int) -> None:
    while world.day < day and not world.finished():
        world.step()


def wait_for_restart(budget_s: float) -> None:
    (WORK / "kill-now").write_text("1", encoding="utf-8")
    started = time.monotonic()
    while not (WORK / "restarted").exists():
        if time.monotonic() - started > budget_s:
            raise RuntimeError("host did not restart the service")
        time.sleep(0.05)


def phase_play(args) -> int:
    problems: list = []
    size = world_4.largest(args.profile)
    out = {"seed": args.seed, "profile": args.profile, "size": size, "kill_day": args.kill_day}
    started = time.monotonic()
    quarter = world_4.make_quarter(args.seed, **size, profile=args.profile)
    service = world_4.Http(args.base)
    world = world_4.World(quarter, service)
    try:
        play_to(world, args.kill_day)
        world_4.audit(world)
        out["before_kill"] = {"day": world.day, "calls": service.calls,
                              "slowest_s": round(service.slowest, 3)}
        out["bursts"], acknowledged = run_bursts(world, args.base, 1, problems)
        world_4.audit(world)

        last = (world.last, world.last_answer)
        wait_for_restart(120)
        out["restart_to_healthy_s"] = round(wait_healthy(args.base, 90), 3)
        service.reconnect()
        world_4.audit(world)                          # acknowledged state survived SIGKILL
        world.last, world.last_answer = last
        world.replay_last()                           # the world's own last request
        out["replayed_after_kill"] = replay(args.base, acknowledged, problems) + 1

        play_to(world, len(quarter["days"]))
        world_4.audit(world)
        more, _ = run_bursts(world, args.base, 2, problems)
        out["bursts"] += more
        out["after_kill"] = {"days": world.result.days, "calls": service.calls,
                             "slowest_s": round(service.slowest, 3), "loss": world.result.loss}
    except world_4.WorldError as error:
        problems.append(f"WorldError: {error}"[:500])
    out["slowest_any_s"] = max([b["slowest_s"] for b in out.get("bursts", [])] + [service.slowest])
    out["wall_s"] = round(time.monotonic() - started, 1)
    out["problems"] = problems
    out["ok"] = not problems
    write("play", out)
    print(json.dumps({k: out[k] for k in ("ok", "problems", "slowest_any_s", "wall_s")}))
    return 0 if out["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("health", "play"))
    parser.add_argument("--base", required=True)
    parser.add_argument("--seed", type=int, default=9301)
    parser.add_argument("--kill-day", type=int, default=90)
    parser.add_argument("--profile", choices=world_4.PROFILES, default="interrupted")
    args = parser.parse_args()
    return phase_health(args) if args.phase == "health" else phase_play(args)


if __name__ == "__main__":
    sys.exit(main())
