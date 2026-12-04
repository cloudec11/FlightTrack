import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tracker  # noqa: E402

FIXTURE = Path(__file__).with_name("fixture_serpapi.json")


def test_money():
    assert tracker.money("CA$1,234") == 1234
    assert tracker.money(912) == 912
    assert tracker.money("") is None


def test_parse_and_summarize():
    obs = tracker.summarize(tracker.parse_serpapi(json.loads(FIXTURE.read_text())))
    assert obs["cheapest"]["price"] == 741 and obs["cheapest"]["stops"] == 1
    assert obs["cheapest_nonstop"]["price"] == 912
    assert obs["price_level"] == "typical"


def test_alert_only_on_new_low_under_target():
    cfg = {"currency": "CAD", "target_price": 950, "alert_on": "nonstop"}
    obs = {"cheapest_nonstop": {"price": 912, "airlines": "Air Transat", "stops": 0, "departs": "x"}}
    key = "k"
    assert tracker.check_alert(cfg, [], key, obs)                      # first time under target
    prior = [{"key": key, "cheapest_nonstop": {"price": 900}}]
    assert tracker.check_alert(cfg, prior, key, obs) is None           # not a new low
    cfg["target_price"] = 800
    assert tracker.check_alert(cfg, [], key, obs) is None              # above target
