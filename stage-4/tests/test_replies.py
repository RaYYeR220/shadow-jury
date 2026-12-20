"""The completed responses kept as bytes until used (app.replies)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.jsonio import encode  # noqa: E402  pylint: disable=wrong-import-position
from app.replies import Replies, split  # noqa: E402  pylint: disable=wrong-import-position

RECORD = {"body": '{"day":1,"note":",\\"idem\\":[ ],\\"known_from\\":"}', "path": "/x",
          "raw": '{"ok":true}', "status": 201}
STATE = {"history_from": 0, "idem": [["ops", "k1", RECORD], ["feed", "k2", RECORD]],
         "known_from": 3, "order": 9}


def test_split_finds_the_state_key_not_text_that_looks_like_it():
    encoded = encode(STATE)
    framed = b"<<" + encoded + b">>"
    rest, kept = split(framed, 2, len(framed) - 2)
    assert rest == encode({k: v for k, v in STATE.items() if k != "idem"})
    assert bytes(kept) == encode(STATE["idem"])


def test_split_refuses_another_layout():
    assert split(encode({"a": 1}), 0, len(encode({"a": 1}))) is None


def test_bytes_are_parsed_on_first_use_and_dumped_as_they_were():
    encoded = encode(STATE)
    rest, kept = split(encoded, 0, len(encoded))
    replies = Replies(raw=kept)
    assert encode({**STATE, "idem": replies.dumped()}) == encoded   # unparsed: same bytes
    assert replies.get(("ops", "k1")) == RECORD
    assert ("feed", "k2") in replies and ("feed", "k3") not in replies
    replies[("feed", "k3")] = RECORD
    assert len(replies) == 3
    assert encode({**STATE, "idem": replies.dumped()}) == encode(
        {**STATE, "idem": STATE["idem"] + [["feed", "k3", RECORD]]})
    assert rest


def test_unparsed_bytes_survive_the_exact_encoder():
    encoded = encode(STATE)
    _, kept = split(encoded, 0, len(encoded))
    huge = {**STATE, "highest_day": 2 ** 70, "idem": Replies(raw=kept).dumped()}
    assert encode(huge) == encode({**STATE, "highest_day": 2 ** 70})
