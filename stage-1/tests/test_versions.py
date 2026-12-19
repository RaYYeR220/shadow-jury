import pytest

from app.versions import inside, is_version, key, parse


@pytest.mark.parametrize("text, expected", [
    ("0.0.0", (0, 0, 0)),
    ("1.2.3", (1, 2, 3)),
    ("10.20.30", (10, 20, 30)),
    ("999999999.0.999999999", (999999999, 0, 999999999)),
])
def test_parse_valid(text, expected):
    assert parse(text) == expected
    assert is_version(text)


@pytest.mark.parametrize("text", [
    "", "1", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03", "00.0.0",
    "1000000000.0.0", "-1.0.0", "+1.0.0", "1.2.3-beta", "v1.2.3", " 1.2.3", "1.2.3 ",
    "1.2.3\n", "1..3", "1.2.", ".1.2", "a.b.c", "1_0.0.0", "\u0661.\u0662.\u0663",
    123, None, 1.0, True, ["1.2.3"], {"v": "1.2.3"},
])
def test_parse_invalid(text):
    with pytest.raises(ValueError):
        parse(text)
    assert not is_version(text)


def test_order_is_numeric_per_component():
    assert key("1.10.0") > key("1.9.0")
    assert key("2.0.0") > key("1.999.999")
    assert key("1.2.10") > key("1.2.9")
    assert sorted(["1.10.0", "1.9.0", "0.0.1", "1.9.10"], key=key) == ["0.0.1", "1.9.0", "1.9.10", "1.10.0"]


def rng(introduced, fixed):
    return {"introduced": introduced, "fixed": fixed}


def test_inside_bounds():
    ranges = [rng("1.0.0", "1.2.0")]
    assert not inside("0.9.9", ranges)
    assert inside("1.0.0", ranges)        # introduced is inclusive
    assert inside("1.1.99", ranges)
    assert not inside("1.2.0", ranges)    # fixed is exclusive
    assert inside("5.0.0", [rng("1.0.0", None)])
    assert inside("0.0.0", [rng(None, "0.0.1")])
    assert inside("7.7.7", [rng(None, None)])


def test_inside_any_range():
    ranges = [rng("1.0.0", "1.2.0"), rng("2.0.0", "2.0.5")]
    assert inside("2.0.4", ranges)
    assert not inside("1.5.0", ranges)
    assert not inside("1.5.0", [])
    assert inside("1.10.0", [rng("1.9.0", "1.11.0")])
