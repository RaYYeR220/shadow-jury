import datetime as dt
import json

from factory.tools import timekeeper as tk

T0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)


def msg(minute, sender_type="Agent", kind="text", content="", name="Engineer", sid="e"):
    return {"inserted_at": (T0 + dt.timedelta(minutes=minute)).isoformat().replace("+00:00", "Z"),
            "sender_type": sender_type, "message_type": kind, "content": content,
            "sender_name": name, "sender_id": sid}


class FakeClock(tk.Clock):
    def __init__(self, tmp_path, pages, **kw):
        args = tk.parse(["--room", "r", "--as", "o/timekeeper", "--lead", "o/lead",
                         "--handle", "Engineer=o/engineer", "--log", str(tmp_path / "t.jsonl"),
                         "--threshold-min", "10"])
        super().__init__(args)
        self.started = T0
        self.pages, self.sent = pages, []

    def run_band(self, *args):
        if args[0] == "room":
            return json.dumps({"messages": self.pages[0]})
        self.sent.append(args[2])
        return "sent x"


def test_no_tick_before_dispatch(tmp_path):
    c = FakeClock(tmp_path, [[msg(0, name="Lead")]])
    assert c.step(T0 + dt.timedelta(minutes=30)) is True
    assert c.sent == []


def test_tick_after_silence_then_waits_a_full_threshold(tmp_path):
    page = [msg(0, "User", content="job"), msg(1, kind="tool_call"), msg(2, content="[EVIDENCE] stage=1")]
    c = FakeClock(tmp_path, [page])
    c.step(T0 + dt.timedelta(minutes=5))
    assert c.sent == []
    c.step(T0 + dt.timedelta(minutes=13))
    assert len(c.sent) == 1 and c.sent[0].startswith("@o/lead [TICK] silent since 12:02 UTC")
    assert "last header EVIDENCE" in c.sent[0]
    c.step(T0 + dt.timedelta(minutes=20))
    assert len(c.sent) == 1
    c.step(T0 + dt.timedelta(minutes=23))
    assert len(c.sent) == 2


def test_third_tick_mentions_last_speaker(tmp_path):
    page = [msg(0, "User", content="job"), msg(1, content="[HANDOFF] x")]
    c = FakeClock(tmp_path, [page])
    for m in (11, 21, 31):
        c.step(T0 + dt.timedelta(minutes=m))
    assert len(c.sent) == 3 and "@o/engineer" in c.sent[2] and "@o/engineer" not in c.sent[1]


def test_activity_resets_and_final_stops(tmp_path):
    page = [msg(0, "User", content="job"), msg(1, content="x")]
    c = FakeClock(tmp_path, [page])
    c.step(T0 + dt.timedelta(minutes=12))
    assert len(c.sent) == 1
    c.pages[0] = page + [msg(15, content="[FINAL] done", name="Lead", sid="l")]
    assert c.step(T0 + dt.timedelta(minutes=40)) is False
    assert len(c.sent) == 1


def test_own_ticks_are_not_activity(tmp_path):
    page = [msg(0, "User", content="job"), msg(1, content="x"),
            msg(12, content="@o/lead [TICK] silent", name="Timekeeper", sid="tk")]
    c = FakeClock(tmp_path, [page])
    c.self_id = "tk"
    room = tk.Room(page, "tk", "FINAL")
    assert room.last["sender_name"] == "Engineer"


def test_quoting_the_final_marker_does_not_end_the_job(tmp_path):
    page = [msg(0, "User", content="job ... Post [FINAL] when done"),
            msg(1, content="@[[abc]] Job accepted; I will post [FINAL] at the end", name="Lead", sid="l")]
    c = FakeClock(tmp_path, [page])
    assert c.step(T0 + dt.timedelta(minutes=14)) is True
    assert len(c.sent) == 1


def test_header_kind_skips_mentions():
    assert tk.header_kind("@[[x-1]] @[[y]] [FINAL] stage=4 done") == "FINAL"
    assert tk.header_kind("@o/lead [TICK] silent") == "TICK"
    assert tk.header_kind("Job accepted [FINAL] later") == "-"
