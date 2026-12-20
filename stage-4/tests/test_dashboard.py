"""Static checks of the dashboard page (stage-2 "Dashboard", R2.27-R2.31, R2-8).

The page's behaviour is walked in a real browser against a running service
(evidence/designer/stage-2/); these checks pin what can be read from the file:
the identifiers, the filter options, that the fleet starts absent, and that
nothing is loaded from another host.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

PAGE = Path(__file__).resolve().parent.parent / "app" / "dashboard.html"
HTML = PAGE.read_text(encoding="utf-8")


class Elements(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []          # (tag, attrs dict)
        self.options = []           # (value, text) of every <option>
        self._option = None

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag == "option":
            self._option = [dict(attrs).get("value"), ""]

    def handle_data(self, data):
        if self._option is not None:
            self._option[1] += data

    def handle_endtag(self, tag):
        if tag == "option" and self._option is not None:
            self.options.append(tuple(self._option))
            self._option = None


def parsed():
    parser = Elements()
    parser.feed(HTML)
    return parser


def by_testid(testid):
    return [(tag, attrs) for tag, attrs in parsed().elements if attrs.get("data-testid") == testid]


def test_file_is_utf8_lf_and_self_contained():
    raw = PAGE.read_bytes()
    raw.decode("utf-8")
    assert b"\r\n" not in raw
    assert HTML.lstrip().lower().startswith("<!doctype html>")


def test_controls_exist_once_with_the_right_elements():
    expected = {
        "dashboard-token": "input",
        "dashboard-open": "button",
        "dashboard-refresh": "button",
        "dashboard-error": "div",
        "exposures-ecosystem": "select",
        "exposures": "div",
        "dashboard-as-of": "input",
        "dashboard-as-of-today": "button",
        "dashboard-known": "input",
    }
    for testid, tag in expected.items():
        found = by_testid(testid)
        assert len(found) == 1, testid
        assert found[0][0] == tag, testid


def test_token_input_is_labelled_and_not_remembered():
    (tag, attrs), = by_testid("dashboard-token")
    assert attrs.get("autocomplete") == "off"
    labels = [a for t, a in parsed().elements if t == "label" and a.get("for") == attrs["id"]]
    assert labels, "the token input needs a visible label"


def test_open_is_the_form_submit_and_refresh_is_not():
    (_, open_attrs), = by_testid("dashboard-open")
    (_, refresh_attrs), = by_testid("dashboard-refresh")
    assert open_attrs.get("type") == "submit"
    assert refresh_attrs.get("type") == "button"


def test_ecosystem_filter_has_exactly_five_options():
    parser = parsed()
    assert [value for value, _ in parser.options] == ["", "plain", "wren", "heron", "crane"]
    (_, attrs), = by_testid("exposures-ecosystem")
    labels = [a for t, a in parser.elements if t == "label" and a.get("for") == attrs["id"]]
    assert labels, "the filter needs a visible label"


def test_error_starts_hidden_and_is_an_alert():
    (_, attrs), = by_testid("dashboard-error")
    assert "hidden" in attrs
    assert attrs.get("role") == "alert"


def test_fleet_elements_are_absent_before_open():
    # summary-* and exposure-* are created only from a successful read.
    for tag, attrs in parsed().elements:
        testid = attrs.get("data-testid", "")
        assert not testid.startswith("summary-"), testid
        assert not testid.startswith("exposure-"), testid
    assert re.search(r'<div[^>]*data-testid="exposures"[^>]*></div>', HTML), "exposures must start empty"


def test_every_named_field_is_rendered_by_the_script():
    for testid in ("summary-day", "summary-open-exposures", "summary-overdue",
                   "summary-exploited-open", "summary-risk"):
        assert f'"{testid}"' in HTML, testid
    for suffix in ("-package", "-version", "-via", "-due", "-state", "-accepted"):
        assert f'"{suffix}"' in HTML, suffix
    assert '"exposure-" + x.deployment_id + "/" + x.advisory_id' in HTML


def test_reads_use_the_bearer_token_and_the_first_fifty():
    assert '"Bearer " + bearer' in HTML
    assert 'read("/summary"' in HTML
    assert '"/exposures?"' in HTML
    assert "const PAGE = 50;" in HTML
    assert 'query.set("ecosystem", chosen)' in HTML
    assert 'query.set("as_of", past)' in HTML
    assert '"as_of=" + past' in HTML
    assert 'query.set("known", known)' in HTML
    assert '"&known=" + known' in HTML


def test_nothing_is_loaded_from_another_host():
    lowered = HTML.lower()
    assert "http://" not in lowered and "https://" not in lowered
    assert not re.search(r"""(src|href|action)\s*=\s*["']?//""", lowered)
    assert not re.search(r"""url\(\s*["']?(//|[a-z]+:)""", lowered)
    assert "@import" not in lowered
    for tag, attrs in parsed().elements:
        assert tag not in ("link", "iframe", "img", "object", "embed"), tag
        if tag == "script":
            assert "src" not in attrs


def test_text_is_inserted_as_text():
    # Ids and versions come from requests; the page never parses them as markup.
    assert "innerHTML" not in HTML
    assert "insertAdjacentHTML" not in HTML
    assert "document.write" not in HTML


def test_as_of_control_is_labelled_and_starts_on_today():
    (_, attrs), = by_testid("dashboard-as-of")
    labels = [a for t, a in parsed().elements if t == "label" and a.get("for") == attrs["id"]]
    assert labels, "the as-of field needs a visible label"
    assert "value" not in attrs
    (_, today), = by_testid("dashboard-as-of-today")
    assert today.get("type") == "button"


def test_known_control_is_labelled_and_starts_disabled():
    (_, attrs), = by_testid("dashboard-known")
    labels = [a for t, a in parsed().elements if t == "label" and a.get("for") == attrs["id"]]
    assert labels, "the known field needs a visible label"
    assert "disabled" in attrs, "known is usable only once an as-of day is set (R4-6)"
    assert "value" not in attrs
    assert "known-error" in attrs.get("aria-describedby", "")


def test_state_keeps_the_three_spec_values_and_acceptance_has_its_own_cell():
    # stage-2 "Dashboard": -state is exploited, else overdue, else open; an accepted
    # exposure is never overdue, so acceptance is shown in its own -accepted cell.
    assert 'if (exposure.exploited) return "exploited";' in HTML
    assert 'if (exposure.overdue) return "overdue";' in HTML
    assert '"accepted until day " + integer(x.accepted_until' in HTML
