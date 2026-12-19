"""Seats cannot change their git identity or borrow the Examiner's."""
import json
from pathlib import Path

import pytest

from factory.hooks import guard

CFG = json.loads((Path(__file__).resolve().parents[1] / "factory" / "roles.json").read_text(encoding="utf-8"))
CFG["workspace"] = "C:/ws"


def denied(seat, command):
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": f"C:/ws/seats/{seat}"}
    return not guard.decide(seat, event, CFG)[0]


@pytest.mark.parametrize("seat", ["lead", "engineer", "optimizer", "designer", "examiner"])
@pytest.mark.parametrize("command", [
    "git -c user.email=examiner@shadowjury.local commit -m x",
    "git config user.email someone@example.test",
    "git config --worktree user.name Examiner",
    "GIT_AUTHOR_EMAIL=x git commit -m y; git -c user.name=Lead commit -m z",
])
def test_identity_changes_are_denied(seat, command):
    assert denied(seat, command)


@pytest.mark.parametrize("seat", ["lead", "engineer", "optimizer", "designer", "examiner"])
@pytest.mark.parametrize("command", ["git config user.name", "git config --get user.email", "git commit -m 'WI-1 x'"])
def test_reading_identity_and_committing_are_allowed(seat, command):
    assert not denied(seat, command)


@pytest.mark.parametrize("seat", ["lead", "engineer", "optimizer", "designer"])
def test_examiner_address_is_reserved(seat):
    assert denied(seat, "git commit --author 'Examiner <examiner@shadowjury.local>' -m x")
