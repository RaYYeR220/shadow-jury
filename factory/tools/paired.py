"""Score a candidate against a control arm, scenario by scenario, the way a judge would.

Each scenario is run twice on the same inputs: once with the control policy and once
with the candidate. Both report a loss (lower is better; the control's must be > 0).
The per-scenario score is the candidate's relative gain over the control, clamped to
[0, 100]:

    score = 0                                            if the candidate broke the scenario
                                                         or produced no value
    score = round(100 * min(1, max(0, (control - candidate) / control)), 1)   otherwise

A scenario where the candidate does worse than the control scores 0, not a negative
number: a losing scenario is a lead, not a veto. It costs what that scenario could have
earned and nothing more, so the number to maximise is `score_mean`, the mean of the
clamped gains over every scenario, broken ones included as 0. `gain_mean_raw` (the
unclamped mean over scenarios that did not break) and wins/ties/losses show where the
losses are, so they can be chased.

    python paired.py summarize --rows a.jsonl [b.jsonl ...] --out summary.json
                     [--latency-limit 1.0] [--baseline-summary prev.json] [--tolerance 0.5]
    python paired.py compare --a one.json --b two.json

Input rows (JSON lines):

    {"scenario": "s-17", "group": "profile-a", "control": 812.5, "candidate": 640.0,
     "broken": null, "slowest_s": 0.42}

`group` is optional. `broken` is null or the reason the candidate broke the scenario.
`slowest_s` is the slowest single response the candidate needed in that scenario. A
row with a null `candidate` and no `broken` reason counts as broken ("no candidate
value"). Two rows with the same (group, scenario) are an error, so shards cannot be
counted twice.

`compare` prints a side-by-side table of two summaries, for a bake-off between two
candidate policies. Exit codes: 0 ok, 1 regressed against the baseline, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

NO_GROUP = "(none)"
REASON_LIMIT = 5


class InputError(Exception):
    pass


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def load_rows(paths) -> list[dict]:
    rows, seen = [], set()
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except OSError as e:
            raise InputError(f"{path}: {e}") from None
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            where = f"{path}:{number}"
            try:
                row = json.loads(line)
            except ValueError as e:
                raise InputError(f"{where}: not JSON: {e}") from None
            rows.append(check_row(row, where))
            key = (rows[-1]["group"], rows[-1]["scenario"])
            if key in seen:
                raise InputError(f"{where}: duplicate scenario {key[1]!r} in group {key[0]!r}")
            seen.add(key)
    if not rows:
        raise InputError("no rows")
    return rows


def check_row(row, where: str) -> dict:
    if not isinstance(row, dict):
        raise InputError(f"{where}: a row must be an object")
    scenario = row.get("scenario")
    if not isinstance(scenario, str) or not scenario:
        raise InputError(f"{where}: `scenario` must be a non-empty string")
    group = row.get("group")
    if group is not None and not isinstance(group, str):
        raise InputError(f"{where}: `group` must be a string")
    control = row.get("control")
    if not _number(control) or control <= 0:
        raise InputError(f"{where}: `control` must be a number > 0")
    candidate = row.get("candidate")
    if candidate is not None and not _number(candidate):
        raise InputError(f"{where}: `candidate` must be a number or null")
    broken = row.get("broken")
    if broken is not None and not isinstance(broken, str):
        raise InputError(f"{where}: `broken` must be null or a string")
    slowest = row.get("slowest_s")
    if slowest is not None and not _number(slowest):
        raise InputError(f"{where}: `slowest_s` must be a number or null")
    if broken is None and candidate is None:
        broken = "no candidate value"
    return {"scenario": scenario, "group": group or NO_GROUP, "control": float(control),
            "candidate": None if candidate is None else float(candidate), "broken": broken,
            "slowest_s": slowest}


def score(row: dict) -> float:
    if row["broken"] is not None or row["candidate"] is None:
        return 0.0
    gain = (row["control"] - row["candidate"]) / row["control"]
    return round(100 * min(1.0, max(0.0, gain)), 1)


def _mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def _r(v, digits):
    return None if v is None else round(v, digits)


def summarize(rows: list[dict], latency_limit: float | None = None, baseline: dict | None = None,
              tolerance: float = 0.5) -> dict:
    scores = [score(r) for r in rows]
    broken = [r for r in rows if r["broken"] is not None]
    ok = [r for r in rows if r["broken"] is None]
    groups: dict[str, list[float]] = {}
    for r, s in zip(rows, scores):
        groups.setdefault(r["group"], []).append(s)
    wins = ties = losses = 0
    for r in ok:
        if math.isclose(r["candidate"], r["control"], rel_tol=1e-9, abs_tol=1e-12):
            ties += 1
        elif r["candidate"] < r["control"]:
            wins += 1
        else:
            losses += 1
    slowest = [r["slowest_s"] for r in rows if r["slowest_s"] is not None]
    slowest_max = max(slowest) if slowest else None
    score_mean = _mean(scores)
    out = {
        "n": len(rows),
        "broken": len(broken),
        "broken_reasons": [{"scenario": r["scenario"], "group": r["group"], "reason": r["broken"]}
                           for r in broken[:REASON_LIMIT]],
        "score_mean": _r(score_mean, 3),
        "score_by_group": {g: _r(_mean(v), 3) for g, v in sorted(groups.items())},
        "score_min": min(scores),
        "gain_mean_raw": _r(_mean((r["control"] - r["candidate"]) / r["control"] for r in ok), 6),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "slowest_s_max": slowest_max,
        "latency_limit": latency_limit,
        "latency_headroom": (_r(latency_limit - slowest_max, 6)
                             if latency_limit is not None and slowest_max is not None else None),
        "over_latency_limit": (sum(1 for s in slowest if s > latency_limit)
                               if latency_limit is not None else None),
        "baseline_score_mean": None,
        "delta_vs_baseline": None,
        "regressed_vs_baseline": None,
    }
    if baseline is not None:
        base = baseline.get("score_mean")
        if not _number(base):
            raise InputError("baseline summary has no numeric score_mean")
        out["baseline_score_mean"] = base
        out["delta_vs_baseline"] = _r(score_mean - base, 3)
        out["regressed_vs_baseline"] = score_mean < base - tolerance
    return out


# --- compare ------------------------------------------------------------------------------

COMPARE_ROWS = ("n", "broken", "score_mean", "score_min", "gain_mean_raw", "wins", "ties", "losses",
                "slowest_s_max", "latency_headroom")


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.4g}" if abs(v) < 1 else f"{v:.2f}"
    return str(v)


def _delta(a, b) -> str:
    if _number(a) and _number(b):
        d = b - a
        return f"{d:+.4g}" if abs(d) < 1 else f"{d:+.2f}"
    return ""


def compare_table(a: dict, b: dict, name_a: str = "a", name_b: str = "b") -> str:
    lines = [f"| metric | {name_a} | {name_b} | {name_b} - {name_a} |", "|---|---:|---:|---:|"]
    for key in COMPARE_ROWS:
        lines.append(f"| {key} | {_fmt(a.get(key))} | {_fmt(b.get(key))} | {_delta(a.get(key), b.get(key))} |")
    ga, gb = a.get("score_by_group") or {}, b.get("score_by_group") or {}
    for g in sorted(set(ga) | set(gb)):
        lines.append(f"| score[{g}] | {_fmt(ga.get(g))} | {_fmt(gb.get(g))} | {_delta(ga.get(g), gb.get(g))} |")
    sa, sb = a.get("score_mean"), b.get("score_mean")
    if _number(sa) and _number(sb) and sa != sb:
        lines.append("")
        lines.append(f"higher score_mean: {name_b if sb > sa else name_a}")
    return "\n".join(lines)


# --- CLI ----------------------------------------------------------------------------------

def _load_json(path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise InputError(f"{path}: {e}") from None
    if not isinstance(data, dict):
        raise InputError(f"{path}: expected a summary object")
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    s = sub.add_parser("summarize")
    s.add_argument("--rows", nargs="+", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--latency-limit", type=float)
    s.add_argument("--baseline-summary")
    s.add_argument("--tolerance", type=float, default=0.5)
    c = sub.add_parser("compare")
    c.add_argument("--a", required=True)
    c.add_argument("--b", required=True)
    a = ap.parse_args(argv)
    try:
        if a.action == "summarize":
            baseline = _load_json(a.baseline_summary) if a.baseline_summary else None
            summary = summarize(load_rows(a.rows), a.latency_limit, baseline, a.tolerance)
            out = Path(a.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(summary, indent=2) + "\n")
            print(json.dumps(summary, indent=2))
            return 1 if summary["regressed_vs_baseline"] else 0
        print(compare_table(_load_json(a.a), _load_json(a.b), Path(a.a).stem, Path(a.b).stem))
        return 0
    except InputError as e:
        print(json.dumps({"error": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
