from __future__ import annotations

import copy
import math
from pathlib import Path

import pytest

from activation_engine.config import ConfigError, load_config, parse_config

from .conftest import BASE_CONFIG

EXAMPLE = Path(__file__).parent.parent / "examples" / "config.toml"


def with_changes(**sections):
    data = copy.deepcopy(BASE_CONFIG)
    data.update(sections)
    return data


def test_example_config_loads():
    config = load_config(EXAMPLE)
    assert config.half_life_days == 30
    assert "Churned" in config.stage_names
    assert config.rule_for("logged_in").limit == 10


def test_rule_limits():
    config = parse_config(BASE_CONFIG)
    assert config.rule_for("signed_up").limit == 1
    assert config.rule_for("invited").limit == 2
    assert config.rule_for("login").limit == math.inf
    assert config.rule_for("unknown") is None


def test_needs_a_stage():
    with pytest.raises(ConfigError, match="at least one"):
        parse_config(with_changes(stages=[]))


def test_missing_key_is_reported():
    with pytest.raises(ConfigError, match="missing 'points'"):
        parse_config(with_changes(scoring=[{"event": "x"}]))


def test_points_must_be_numbers():
    with pytest.raises(ConfigError, match="must be a number"):
        parse_config(with_changes(scoring=[{"event": "x", "points": "5"}]))


def test_max_count_needs_repeat():
    with pytest.raises(ConfigError, match="needs 'repeat = true'"):
        parse_config(with_changes(scoring=[{"event": "x", "points": 1, "max_count": 3}]))


def test_duplicate_events_rejected():
    rules = [{"event": "x", "points": 1}, {"event": "x", "points": 2}]
    with pytest.raises(ConfigError, match="scored more than once"):
        parse_config(with_changes(scoring=rules))


def test_override_cannot_reuse_stage_name():
    overrides = [{"name": "Customer", "event": "canceled"}]
    with pytest.raises(ConfigError, match="duplicate stage names"):
        parse_config(with_changes(override_stages=overrides))


@pytest.mark.parametrize(
    ("when", "message"),
    [
        ("stage:Nope", "does not match any stage"),
        ("tier:Nope", "does not match any tier"),
        ("signal:sleepy", "does not match any signal"),
        ("color:red", "unknown trigger kind"),
        ("no-colon", "must look like"),
    ],
)
def test_task_triggers_validated(when, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(with_changes(tasks=[{"when": when, "title": "t"}]))


def test_task_title_placeholders_validated():
    with pytest.raises(ConfigError, match="unknown placeholder"):
        parse_config(with_changes(tasks=[{"when": "tier:Hot", "title": "Hi {name}"}]))


@pytest.mark.parametrize("value", [0, -3, "7"])
def test_half_life_must_be_positive(value):
    with pytest.raises(ConfigError, match="half_life_days"):
        parse_config(with_changes(engine={"half_life_days": value}))


def test_threshold_must_not_be_negative():
    with pytest.raises(ConfigError, match="score_change_threshold"):
        parse_config(with_changes(engine={"score_change_threshold": -1}))


def test_invalid_toml(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("[[stages]\nname = 1")
    with pytest.raises(ConfigError, match=r"bad\.toml"):
        load_config(bad)
