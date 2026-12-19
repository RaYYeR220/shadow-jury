import json
import subprocess
import sys
from pathlib import Path

import pytest

from factory.tools import paired

PAIRED = Path(paired.__file__)


def write_rows(path: Path, rows) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def row(scenario, control, candidate, group=None, broken=None, slowest=None):
    r = {"scenario": scenario, "control": control, "candidate": candidate, "broken": broken, "slowest_s": slowest}
    if group is not None:
        r["group"] = group
    return r


def cli(*args):
    return subprocess.run([sys.executable, str(PAIRED), *map(str, args)], capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


def test_score_clamps_both_ends_and_zeroes_broken():
    assert paired.score(paired.check_row(row("a", 100, 80), "x")) == 20.0
    assert paired.score(paired.check_row(row("b", 100, 130), "x")) == 0.0       # worse than control
    assert paired.score(paired.check_row(row("c", 100, -50), "x")) == 100.0     # capped at 100
    assert paired.score(paired.check_row(row("d", 3, 2), "x")) == 33.3
    assert paired.score(paired.check_row(row("e", 100, 10, broken="timeout"), "x")) == 0.0
    assert paired.score(paired.check_row(row("f", 100, None), "x")) == 0.0


def test_summary_math(tmp_path):
    rows = write_rows(tmp_path / "rows.jsonl", [
        row("s1", 100, 50, "g1", slowest=0.2),      # 50
        row("s2", 100, 120, "g1", slowest=0.9),     # 0, a loss
        row("s3", 200, 200, "g2", slowest=0.1),     # 0, a tie
        row("s4", 100, 90, "g2", broken="wrong answer", slowest=1.5),
    ])
    out = tmp_path / "out.json"
    r = cli("summarize", "--rows", rows, "--out", out, "--latency-limit", "1.0")
    assert r.returncode == 0, r.stdout + r.stderr
    s = json.loads(out.read_text())
    assert s["n"] == 4 and s["broken"] == 1
    assert s["broken_reasons"] == [{"scenario": "s4", "group": "g2", "reason": "wrong answer"}]
    assert s["score_mean"] == 12.5
    assert s["score_by_group"] == {"g1": 25.0, "g2": 0.0}
    assert s["score_min"] == 0.0
    assert s["gain_mean_raw"] == pytest.approx((0.5 - 0.2 + 0.0) / 3, abs=1e-6)
    assert (s["wins"], s["ties"], s["losses"]) == (1, 1, 1)
    assert s["slowest_s_max"] == 1.5
    assert s["latency_headroom"] == pytest.approx(-0.5)
    assert s["over_latency_limit"] == 1
    assert s["regressed_vs_baseline"] is None


def test_rows_from_several_files_and_missing_candidate(tmp_path):
    a = write_rows(tmp_path / "a.jsonl", [row("s1", 10, 5)])
    b = write_rows(tmp_path / "b.jsonl", [row("s2", 10, None), {"scenario": "s3", "control": 10, "candidate": 9}])
    s = paired.summarize(paired.load_rows([a, b]))
    assert s["n"] == 3 and s["broken"] == 1
    assert s["broken_reasons"][0]["reason"] == "no candidate value"
    assert s["score_by_group"] == {paired.NO_GROUP: pytest.approx((50 + 0 + 10) / 3, abs=1e-3)}
    assert s["slowest_s_max"] is None and s["latency_headroom"] is None


def test_regression_against_baseline(tmp_path):
    rows = write_rows(tmp_path / "rows.jsonl", [row("s1", 100, 80), row("s2", 100, 80)])   # mean 20
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"score_mean": 20.4}))
    out = tmp_path / "out.json"
    r = cli("summarize", "--rows", rows, "--out", out, "--baseline-summary", base)
    s = json.loads(out.read_text())
    assert r.returncode == 0 and s["regressed_vs_baseline"] is False and s["delta_vs_baseline"] == -0.4
    base.write_text(json.dumps({"score_mean": 21.0}))
    r = cli("summarize", "--rows", rows, "--out", out, "--baseline-summary", base, "--tolerance", "0.5")
    assert r.returncode == 1 and json.loads(out.read_text())["regressed_vs_baseline"] is True


@pytest.mark.parametrize("bad, message", [
    ({"scenario": "s", "control": 0, "candidate": 1}, "control"),
    ({"scenario": "s", "control": -2, "candidate": 1}, "control"),
    ({"scenario": "", "control": 1, "candidate": 1}, "scenario"),
    ({"scenario": "s", "control": 1, "candidate": "x"}, "candidate"),
    ({"scenario": "s", "control": 1, "candidate": 1, "broken": 3}, "broken"),
])
def test_bad_rows_are_refused(tmp_path, bad, message):
    rows = write_rows(tmp_path / "rows.jsonl", [bad])
    r = cli("summarize", "--rows", rows, "--out", tmp_path / "o.json")
    assert r.returncode == 2 and message in r.stdout


def test_duplicate_scenarios_are_refused(tmp_path):
    a = write_rows(tmp_path / "a.jsonl", [row("s1", 10, 5, "g")])
    b = write_rows(tmp_path / "b.jsonl", [row("s1", 10, 6, "g")])
    with pytest.raises(paired.InputError, match="duplicate"):
        paired.load_rows([a, b])
    c = write_rows(tmp_path / "c.jsonl", [row("s1", 10, 6, "other")])
    assert len(paired.load_rows([a, c])) == 2


def test_compare_prints_side_by_side(tmp_path):
    one = paired.summarize([paired.check_row(row("s1", 100, 80, "g"), "x")])
    two = paired.summarize([paired.check_row(row("s1", 100, 60, "g"), "x")])
    (tmp_path / "one.json").write_text(json.dumps(one))
    (tmp_path / "two.json").write_text(json.dumps(two))
    r = cli("compare", "--a", tmp_path / "one.json", "--b", tmp_path / "two.json")
    assert r.returncode == 0
    assert "| score_mean | 20.00 | 40.00 | +20.00 |" in r.stdout
    assert "| score[g] | 20.00 | 40.00 | +20.00 |" in r.stdout
    assert "higher score_mean: two" in r.stdout
