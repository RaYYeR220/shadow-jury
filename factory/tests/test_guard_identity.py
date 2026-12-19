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


ALL_SEATS = ["lead", "engineer", "optimizer", "designer", "examiner"]


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("command", [
    # identity through the environment
    "GIT_AUTHOR_NAME=Examiner git commit -m x",
    "export GIT_COMMITTER_EMAIL=someone@example.test",
    "$env:GIT_AUTHOR_EMAIL = 'someone@example.test'; git commit -m z",
    "Set-Item Env:GIT_AUTHOR_NAME Examiner",
    "set GIT_AUTHOR_DATE=2026-01-01T00:00:00",
    "GIT_COMMITTER_DATE='2026-01-01 00:00' git commit -m x",
    "env GIT_COMMITTER_NAME=Lead git merge seat/engineer",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=X git commit -m y",
    "GIT_CONFIG_PARAMETERS=\"'user.name'='X'\" git commit -m y",
    "$env:GIT_CONFIG_KEY_0='author.email'",
    # identity through the command line
    "git commit --author='Lead <lead@shadowjury.local>' -m x",
    "git commit --author=x -m y",
    "git -C . commit -m x --author \"A <a@b.test>\"",
    "git -c author.name=X commit -m y",
    "git -c 'committer.email=x@y.test' commit -m y",
    "git -c \"user.email\"=x@y.test commit -m y",
    "git --config-env=user.name=NAME commit -m x",
    "git commit -C HEAD~1",
    "git commit -c abc1234",
    "git commit --reuse-message=abc1234",
    "git commit --reedit-message abc1234",
    "git commit --date='2026-01-01' -m x",
    "git am < fix.mbox",
    "git -C . am -3 x.patch",
    "git fast-import < stream.txt",
    # identity through config
    "git config author.email x@y.test",
    "git config --worktree committer.name X",
    "git config \"user.name\" \"X\"",
    "git config 'user.email' x@y.test",
    "git config set user.email x@y.test",
    "git config --replace-all user.name X",
    "git config --unset user.name",
    "git config --unset-all user.email",
    "git config --worktree --unset user.name",
    "git config unset user.name",
    "git config --remove-section user",
])
def test_every_identity_route_is_denied(seat, command):
    assert denied(seat, command), (seat, command)


@pytest.mark.parametrize("seat", ALL_SEATS)
@pytest.mark.parametrize("command", [
    "git log --author=Engineer --oneline -10",
    "git shortlog -sn --author lead",
    "git -C . rev-list --count --author=designer HEAD",
    "git log --date=short --format='%h %an %ad' -5",
    "git config --get user.name",
    "git config --list --show-origin",
    "git var GIT_AUTHOR_IDENT",
    "git commit -am 'WI-2 reject an empty name (R1.4)'",
    "git commit -m 'WI-3 config: read the author list (R2.1)'",
    "git merge --no-ff seat/engineer -m 'merge WI-3'",
])
def test_identity_reads_and_ordinary_commits_are_allowed(seat, command):
    assert not denied(seat, command), (seat, command)


def test_identity_denials_say_why():
    event = {"tool_name": "Bash", "tool_input": {"command": "git commit --author=x -m y"}, "cwd": "C:/ws/seats/engineer"}
    ok, why = guard.decide("engineer", event, CFG)
    assert not ok and "git identity" in why
    event["tool_input"]["command"] = "git log --author=examiner@shadowjury.local --oneline"
    ok, why = guard.decide("engineer", event, CFG)
    assert not ok and "Examiner's address" in why
