"""Versions of the four ecosystems (stage-2 "Versions", R2-2, R2-3).

Besides fixed examples, each ordered ecosystem is checked against a comparator
written directly from the specification's rules, on seeded random texts: the
sign of ``key(a)`` vs ``key(b)`` must equal the comparator's for every pair.
"""

import random
import re

import pytest

from app.versions import ECOSYSTEMS, MAX_LENGTH, inside, is_version, key, parse


def older(eco, a, b):
    return key(eco, a) < key(eco, b)


def same(eco, a, b):
    return key(eco, a) == key(eco, b)


def chain(eco, texts):
    """Each text is strictly older than the next."""
    for a, b in zip(texts, texts[1:]):
        assert older(eco, a, b), (a, b)
        assert not older(eco, b, a), (a, b)
        assert not same(eco, a, b), (a, b)


def test_ecosystems():
    assert ECOSYSTEMS == ("plain", "wren", "heron", "crane")
    assert MAX_LENGTH == 64


@pytest.mark.parametrize("bad", ["", "npm", "Plain", None, 1])
def test_unknown_ecosystem(bad):
    with pytest.raises(ValueError):
        parse(bad, "1.0.0")
    assert not is_version(bad, "1.0.0")


@pytest.mark.parametrize("eco", ECOSYSTEMS)
@pytest.mark.parametrize("text", [123, None, 1.0, True, ["1.0.0"], {"v": "1.0.0"}, b"1.0.0"])
def test_non_strings(eco, text):
    assert not is_version(eco, text)
    with pytest.raises(ValueError):
        key(eco, text)


# --- plain ------------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("0.0.0", (0, 0, 0)),
    ("1.2.3", (1, 2, 3)),
    ("10.20.30", (10, 20, 30)),
    ("999999999.0.999999999", (999999999, 0, 999999999)),
])
def test_plain_valid(text, expected):
    assert parse("plain", text) == expected
    assert is_version("plain", text)


@pytest.mark.parametrize("text", [
    "", "1", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03", "00.0.0",
    "1000000000.0.0", "-1.0.0", "+1.0.0", "1.2.3-beta", "1.2.3+b", "v1.2.3", " 1.2.3", "1.2.3 ",
    "1.2.3\n", "1..3", "1.2.", ".1.2", "a.b.c", "1_0.0.0", "\u0661.\u0662.\u0663", "1:1.0.0",
])
def test_plain_invalid(text):
    assert not is_version("plain", text)
    with pytest.raises(ValueError):
        key("plain", text)


def test_plain_order():
    chain("plain", ["0.0.1", "1.9.0", "1.9.10", "1.10.0", "2.0.0"])
    assert older("plain", "1.999.999", "2.0.0")


# --- wren -------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "1.4.0", "1.4.0-rc.2", "1.4.0+exp.7", "1.4.0-rc.2+exp.7", "0.0.0-0", "1.0.0-alpha-1",
    "1.0.0--", "1.0.0-a.b.c.d", "1.0.0+01.002", "1.0.0-x+y-z", "1.0.0-999999999",
    "1.0.0-0a", "1.0.0-01a", "1.0.0-A.Z.z", "999999999.999999999.999999999",
])
def test_wren_valid(text):
    assert is_version("wren", text)


@pytest.mark.parametrize("text", [
    "1.0", "1.0.0.0", "01.0.0", "1.0.0-", "1.0.0+", "1.0.0-.a", "1.0.0-a.", "1.0.0-a..b",
    "1.0.0-01", "1.0.0-00", "1.0.0-1234567890", "1.0.0-a_b", "1.0.0-a b", "1.0.0+a+b",
    "1.0.0+a.", "1.0.0-a+", "1.0.0-é", "v1.0.0", "1.0.0 ", "1.0.0~rc1", "1:1.0.0",
])
def test_wren_invalid(text):
    assert not is_version("wren", text)


def test_wren_order_examples():
    # Rule 3 here makes a numeric identifier NEWER than an alphanumeric one.
    chain("wren", ["1.0.0-alpha", "1.0.0-alpha.beta", "1.0.0-alpha.1", "1.0.0-beta",
                   "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0-0", "1.0.0-7",
                   "1.0.0", "1.0.1-0", "1.0.1"])
    assert older("wren", "1.0.0-alpha", "1.0.0-1")       # numeric newer than alphanumeric
    assert not older("wren", "1.0.0-1", "1.0.0-alpha")
    assert older("wren", "1.0.0-alpha", "1.0.0-alpha.1")  # shorter prefix is older
    assert older("wren", "1.0.0-alpha.a", "1.0.0-alpha.1")
    assert older("wren", "1.0.0-B", "1.0.0-a")            # strings compare by character
    assert older("wren", "1.0.0-a-b", "1.0.0-a.b") is False
    assert older("wren", "1.0.0-2", "1.0.0-10")
    assert older("wren", "1.0.0-0a", "1.0.0-10")          # "0a" is alphanumeric


def test_wren_build_metadata_is_ignored():
    assert same("wren", "1.0.0+a", "1.0.0+b")
    assert same("wren", "1.0.0", "1.0.0+exp.7")
    assert same("wren", "1.0.0-rc.1+a", "1.0.0-rc.1")
    assert not same("wren", "1.0.0-rc.1", "1.0.0")


# --- heron ------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "2.0", "1.4.2", "1!0.3", "2.0rc1", "2.0.post3", "3.1.dev0", "1", "1.2.3.4.5", "0!0",
    "999999999!999999999", "1.0a0", "1.0b12", "1!2.0.post0", "1.0.0.0.0rc0",
])
def test_heron_valid(text):
    assert is_version("heron", text)


@pytest.mark.parametrize("text", [
    "", "1.2.3.4.5.6", "01.0", "1.01", "01!1.0", "!1.0", "1!", "1!!1", "1.0a", "1.0.a1",
    "1.0rc", "1.0c1", "1.0RC1", "1.0-rc1", "1.0.post", "1.0post1", "1.0.dev", "1.0dev1",
    "1.0a1.post1", "1.0rc1.dev0", "1.0.post1.dev0", "1.0a01", "1.0.post01", "1.0+local",
    "v1.0", "1.0 ", "1.", ".1", "1..0", "1:1.0", "1.0.0-1", "1234567890",
])
def test_heron_invalid(text):
    assert not is_version("heron", text)


def test_heron_order_examples():
    chain("heron", ["2.0.dev1", "2.0a0", "2.0b0", "2.0rc0", "2.0", "2.0.post0"])
    chain("heron", ["1.0.dev0", "1.0.dev5", "1.0a1", "1.0a2", "1.0a10", "1.0b1", "1.0rc1",
                    "1.0", "1.0.post1", "1.0.1.dev0", "1.0.1", "1.1", "2", "1!0.1"])
    assert same("heron", "2.0", "2.0.0")
    assert same("heron", "2", "2.0.0.0.0")
    assert same("heron", "0!1.0", "1.0")
    assert same("heron", "2.0rc1", "2.0.0rc1")
    assert older("heron", "1.0.0.0.1", "1.0.1")
    assert older("heron", "9.9", "1!0")


# --- crane ------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "1.2", "1.2-3", "2:0.9~rc1-1", "1.10+dfsg.1", "0", "1", "0:1", "1.0~", "1~~", "1a",
    "1.0-~", "1.0-a.b+c~d", "01", "1.000000001", "999999999", "999999999:1", "1-0",
    "1.2.3.4.5.6.7.8.9", "1+", "1.", "1A-Z",
])
def test_crane_valid(text):
    assert is_version("crane", text)


@pytest.mark.parametrize("text", [
    "", "a1", ".1", "~1", "+1", "-1", "1-", "1-2-3", "1.0-rc-1", "1:", ":1", "01:1", "1:2:3",
    "a:1", "1:a", "1_0", "1 0", "1,0", "1/0", "1.0-a_b", "1234567890", "1.1234567890",
    "1-1234567890", "1234567890:1", "1.é", "1:1-", "1:-1",
])
def test_crane_invalid(text):
    assert not is_version("crane", text)


def test_crane_order_examples():
    chain("crane", ["1.0~rc1", "1.0", "1.0a", "1.0.1"])
    chain("crane", ["1.0~~", "1.0~", "1.0", "1.0A", "1.0a", "1.0.", "1.0+"])
    chain("crane", ["1.2-1", "1.2-2", "1.2-10", "1.10", "1:0.1", "2:0.1~rc1-1", "2:0.1"])
    chain("crane", ["1.0-0~", "1.0", "1.0-0.1", "1.0-1"])
    assert same("crane", "1.2", "1.2-0")
    assert same("crane", "1.2-00", "1.2-0")
    assert same("crane", "01", "1")
    assert same("crane", "1.001", "1.1")
    assert same("crane", "0:1.2", "1.2")
    assert same("crane", "1a", "1a0")            # an empty digit run is 0
    assert not same("crane", "1.0", "1.0.0")
    assert older("crane", "1.0", "1.0.0")
    assert older("crane", "9", "10")
    assert older("crane", "1.9", "1.10")
    assert older("crane", "1-9", "1-10")
    assert older("crane", "99:1", "100:0")


# --- length cap -------------------------------------------------------------


@pytest.mark.parametrize("eco, longest", [
    ("wren", "1.0.0-" + "a" * 58),
    ("wren", "1.0.0+" + "b" * 58),
    ("heron", "999999999!" + ".".join(["999999999"] * 4) + ".9.post99999999"),
    ("crane", "1." + "a" * 62),
    ("crane", "1-" + "0" * 9 + "a" * 53),
])
def test_length_cap(eco, longest):
    assert len(longest) == MAX_LENGTH
    assert is_version(eco, longest)
    assert not is_version(eco, longest + "a" if eco != "heron" else longest + "9")
    with pytest.raises(ValueError):
        key(eco, longest + "a")


def test_heron_longest_form_is_refused():
    longest = "999999999!" + ".".join(["999999999"] * 5) + ".post999999999"
    assert len(longest) == 73
    assert not is_version("heron", longest)


# --- reference comparators, straight from the specification -----------------


def sign(x):
    return (x > 0) - (x < 0)


def cmp_plain(a, b):
    pa, pb = [int(x) for x in a.split(".")], [int(x) for x in b.split(".")]
    return sign((pa > pb) - (pa < pb))


def cmp_wren(a, b):
    def split(text):
        text = text.split("+", 1)[0]
        core, _, pre = text.partition("-")
        return [int(x) for x in core.split(".")], (pre.split(".") if pre else None)
    ca, pa = split(a)
    cb, pb = split(b)
    if ca != cb:
        return -1 if ca < cb else 1
    if pa is None or pb is None:
        return 0 if pa is pb else (1 if pa is None else -1)
    for x, y in zip(pa, pb):
        if x == y:
            continue
        xn, yn = x.isdigit(), y.isdigit()
        if xn and yn:
            return -1 if int(x) < int(y) else 1
        if xn != yn:
            return 1 if xn else -1
        return -1 if x < y else 1
    return sign(len(pa) - len(pb))


_HERON = re.compile(r"(?:(\d+)!)?([\d.]+?)(?:(a|b|rc)(\d+)|\.(post|dev)(\d+))?$")


def cmp_heron(a, b):
    def split(text):
        m = _HERON.match(text)
        rel = [int(x) for x in m.group(2).split(".")]
        rel += [0] * (5 - len(rel))
        kind = m.group(3) or m.group(5)
        num = int(m.group(4) or m.group(6) or 0)
        return int(m.group(1) or 0), rel, ["dev", "a", "b", "rc", None, "post"].index(kind), num
    x, y = split(a), split(b)
    return sign((x > y) - (x < y))


def _crane_char(c):
    return {"~": -1, ".": 1000, "+": 1001}.get(c, ord(c))   # the end of a run is 0


def _cmp_nondigit(x, y):
    for i in range(max(len(x), len(y))):
        cx = _crane_char(x[i]) if i < len(x) else 0   # the end of a run
        cy = _crane_char(y[i]) if i < len(y) else 0
        if cx != cy:
            return -1 if cx < cy else 1
    return 0


def _cmp_part(x, y):
    i = j = 0
    while i < len(x) or j < len(y):
        k = i
        while k < len(x) and not x[k].isdigit():
            k += 1
        m = j
        while m < len(y) and not y[m].isdigit():
            m += 1
        r = _cmp_nondigit(x[i:k], y[j:m])
        if r:
            return r
        i, j = k, m
        while k < len(x) and x[k].isdigit():
            k += 1
        while m < len(y) and y[m].isdigit():
            m += 1
        dx, dy = int(x[i:k] or 0), int(y[j:m] or 0)
        if dx != dy:
            return -1 if dx < dy else 1
        i, j = k, m
    return 0


def cmp_crane(a, b):
    def split(text):
        epoch, _, rest = text.rpartition(":") if ":" in text else ("0", "", text)
        upstream, _, revision = rest.partition("-")
        return int(epoch), upstream, revision or "0"
    (ea, ua, ra), (eb, ub, rb) = split(a), split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


def gen_plain(r):
    return ".".join(str(r.choice([0, 1, 2, 9, 10, 11])) for _ in range(3))


def gen_wren(r):
    text = gen_plain(r)
    if r.random() < 0.7:
        ids = [r.choice(["0", "1", "2", "10", "a", "b", "A", "alpha", "beta", "rc", "a-b", "-", "0a", "1-"])
               for _ in range(r.randint(1, 4))]
        text += "-" + ".".join(ids)
    if r.random() < 0.3:
        text += "+" + ".".join(r.choice(["b", "01", "x-y"]) for _ in range(r.randint(1, 2)))
    return text


def gen_heron(r):
    text = ".".join(str(r.choice([0, 0, 1, 2, 10])) for _ in range(r.randint(1, 5)))
    if r.random() < 0.2:
        text = f"{r.choice([0, 1, 2])}!" + text
    suffix = r.choice([None, None, "a", "b", "rc", ".post", ".dev"])
    if suffix:
        text += suffix + str(r.choice([0, 1, 2, 10]))
    return text


def gen_crane_part(r, first_digit):
    alphabet = "0011229.+~aAzZ~"
    text = r.choice("0123456789") if first_digit else ""
    text += "".join(r.choice(alphabet) for _ in range(r.randint(0 if first_digit else 1, 6)))
    return text


def gen_crane(r):
    text = gen_crane_part(r, True)
    if r.random() < 0.2:
        text = f"{r.choice([0, 1, 2])}:" + text
    if r.random() < 0.5:
        text += "-" + gen_crane_part(r, False)
    return text


@pytest.mark.parametrize("eco, gen, cmp", [
    ("plain", gen_plain, cmp_plain),
    ("wren", gen_wren, cmp_wren),
    ("heron", gen_heron, cmp_heron),
    ("crane", gen_crane, cmp_crane),
])
def test_key_matches_reference(eco, gen, cmp):
    r = random.Random(20261220)
    texts = sorted({gen(r) for _ in range(400)})
    for text in texts:
        assert is_version(eco, text), text
    for a in texts:
        ka = key(eco, a)
        for b in texts:
            kb = key(eco, b)
            expected = cmp(a, b)
            got = (ka > kb) - (ka < kb)
            assert got == expected, (a, b, got, expected)
            assert (ka == kb) == (expected == 0)
            assert (hash(ka) == hash(kb)) or expected != 0


def test_reference_crane_sanity():
    # The reference comparator itself honours the specification's examples.
    assert cmp_crane("1.0~rc1", "1.0") == -1
    assert cmp_crane("1.0", "1.0a") == -1
    assert cmp_crane("1.0a", "1.0.1") == -1
    assert cmp_crane("1.2", "1.2-0") == 0


# --- ranges -----------------------------------------------------------------


def rng(introduced, fixed):
    return {"introduced": introduced, "fixed": fixed}


def test_inside_plain_bounds():
    ranges = [rng("1.0.0", "1.2.0")]
    assert not inside("plain", "0.9.9", ranges)
    assert inside("plain", "1.0.0", ranges)        # introduced is inclusive
    assert inside("plain", "1.1.99", ranges)
    assert not inside("plain", "1.2.0", ranges)    # fixed is exclusive
    assert inside("plain", "5.0.0", [rng("1.0.0", None)])
    assert inside("plain", "0.0.0", [rng(None, "0.0.1")])
    assert inside("plain", "7.7.7", [rng(None, None)])
    assert not inside("plain", "1.5.0", [])


def test_inside_any_range():
    ranges = [rng("1.0.0", "1.2.0"), rng("2.0.0", "2.0.5")]
    assert inside("plain", "2.0.4", ranges)
    assert not inside("plain", "1.5.0", ranges)
    assert inside("plain", "1.10.0", [rng("1.9.0", "1.11.0")])


def test_inside_uses_each_ecosystem_order():
    assert inside("heron", "2.0.0", [rng("2.0", "2.1")])           # same version as introduced
    assert not inside("heron", "2.0", [rng("1.0", "2.0.0")])       # same version as fixed
    assert inside("heron", "2.0rc1", [rng("1.0", "2.0")])
    assert not inside("heron", "2.0.post1", [rng("1.0", "2.0")])
    assert inside("crane", "1.0~rc1", [rng("0.9", "1.0")])
    assert not inside("crane", "1.0-0", [rng("0.9", "1.0")])
    assert inside("crane", "1.0-1", [rng("1.0", None)])
    assert inside("wren", "1.0.0-rc.1", [rng("1.0.0-alpha", "1.0.0")])
    assert not inside("wren", "1.0.0+build", [rng("0.1.0", "1.0.0")])


def test_inside_refuses_foreign_text():
    with pytest.raises(ValueError):
        inside("plain", "2.0", [rng(None, None)])
    with pytest.raises(ValueError):
        inside("crane", "1.0", [rng("1.0-rc-1", None)])
