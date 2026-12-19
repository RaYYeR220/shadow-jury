import subprocess, sys
from pathlib import Path
from factory import build_mandates as bm
from factory.setup import new_run, seats

SEATS = ["lead", "engineer", "optimizer", "designer", "examiner", "timekeeper"]
MODEL_SEATS = [s for s in SEATS if s != "timekeeper"]

def test_generated_up_to_date(kit_dir):
    r = subprocess.run([sys.executable, str(kit_dir/"factory"/"build_mandates.py"), "--check"], cwd=kit_dir)
    assert r.returncode == 0

def test_one_mandate_per_seat_everywhere(kit_dir):
    assert sorted(p.stem for p in (kit_dir/"mandates").glob("*.md")) == sorted(SEATS)
    assert sorted(p.stem for p in (kit_dir/"mandates-src").glob("*.md")) == sorted(SEATS + ["protocol"])
    assert sorted(new_run.MANDATES) == sorted(SEATS)
    assert sorted(seats.SEATS) == sorted(SEATS)
    assert sorted(new_run.SEATS) == sorted(s for s in MODEL_SEATS if s != "lead")  # the Lead works in result/

def test_headers(kit_dir):
    for s in SEATS:
        lines = (kit_dir/"mandates"/f"{s}.md").read_text(encoding="utf-8").splitlines()
        assert lines[0].startswith("Harness: ") and len(lines[0]) > 9
        assert lines[1].startswith("Model: ") and "PENDING" not in lines[1]

def test_model_seats_run_claude_code_on_opus(kit_dir):
    for s in MODEL_SEATS:
        harness, model, effort = seats.mandate_header(kit_dir/"mandates"/f"{s}.md")
        assert (harness, model) == ("Claude Code", seats.CLAUDE_MODEL), s
        assert effort in ("low", "medium", "high", "xhigh", "max"), s
    assert seats.CLAUDE_MODEL == "claude-opus-5-5"

def test_timekeeper_is_a_program_without_a_model(kit_dir):
    harness, model, _ = seats.mandate_header(kit_dir/"mandates"/"timekeeper.md")
    assert harness.startswith("Script") and "timekeeper.py" in harness
    assert model.startswith("none")
    assert seats.SEATS["timekeeper"][2] is None  # no checkout: a Band identity only

def test_protocol_in_every_mandate(kit_dir):
    proto = (kit_dir/"mandates-src"/"protocol.md").read_text(encoding="utf-8").strip()
    for s in SEATS:
        assert proto in (kit_dir/"mandates"/f"{s}.md").read_text(encoding="utf-8")

def test_only_examiner_posts_verdicts_and_runs_the_gate(kit_dir):
    for s in SEATS:
        t = (kit_dir/"mandates-src"/f"{s}.md").read_text(encoding="utf-8")
        if s == "examiner":
            assert "result=PASS|FAIL" in t and "accept_check.py" in t and "faultproxy.py" in t
        else:
            assert "result=PASS" not in t and "accept_check.py" not in t and "faultproxy.py" not in t, s
