from __future__ import annotations

import pytest

from activation_engine.actions import Action, load_state, plan, save_state, tags_for
from activation_engine.engine import evaluate

from .conftest import at, ev, make_config


def actions_of(actions, kind):
    return [a.data for a in actions if a.type == kind]


def test_first_sight_of_an_account(config):
    current = evaluate([ev("a", "signed_up", 0)], config, at(1))
    actions, _ = plan({}, current, config, at(1))
    assert actions_of(actions, "move_stage") == [{"from": None, "to": "Signed Up"}]
    assert actions_of(actions, "add_tag") == [{"tag": "Stage: Signed Up"}, {"tag": "Tier: Cold"}]
    assert actions_of(actions, "set_score") == [{"score": 5}]


def test_no_changes_means_no_actions(config):
    events = [ev("a", "signed_up", 0)]
    previous = evaluate(events, config, at(1))
    _, saved = plan({}, previous, config, at(1))
    actions, _ = plan(saved, evaluate(events, config, at(2)), config, at(2))
    assert actions == []


def test_stage_change_swaps_tags(config):
    previous = evaluate([ev("a", "signed_up", 0)], config, at(1))
    current = evaluate([ev("a", "signed_up", 0), ev("a", "connected", 1)], config, at(2))
    actions, _ = plan(previous, current, config, at(2))
    assert actions_of(actions, "move_stage") == [{"from": "Signed Up", "to": "Connected"}]
    assert actions_of(actions, "remove_tag") == [{"tag": "Stage: Signed Up"}]
    assert actions_of(actions, "add_tag") == [{"tag": "Stage: Connected"}]


def test_action_order_within_an_account(config):
    previous = evaluate([ev("a", "signed_up", 0)], config, at(1))
    current = evaluate([ev("a", "signed_up", 0), ev("a", "connected", 1)], config, at(2))
    actions, _ = plan(previous, current, config, at(2))
    assert [a.type for a in actions] == ["move_stage", "remove_tag", "add_tag", "set_score"]


def test_tasks_fire_once_when_condition_starts(config):
    events = [ev("a", "signed_up", 0)]
    first, saved = plan({}, evaluate(events, config, at(1)), config, at(1))
    assert actions_of(first, "create_task") == []

    stalled, saved = plan(saved, evaluate(events, config, at(3)), config, at(3))
    assert actions_of(stalled, "create_task") == [
        {
            "title": "Unstick a in Signed Up",
            "due_at": at(5).isoformat(),
            "reason": "signal:stalled",
        }
    ]

    again, _ = plan(saved, evaluate(events, config, at(4)), config, at(4))
    assert actions_of(again, "create_task") == []


def test_task_title_uses_rounded_score(config):
    events = [
        ev("a", "signed_up", 0),
        ev("a", "connected", 0),
        ev("a", "dashboard", 0),
        ev("a", "invited", 0),
        ev("a", "invited", 1),
    ]
    actions, _ = plan({}, evaluate(events, config, at(1)), config, at(1))
    assert [t["title"] for t in actions_of(actions, "create_task")] == ["Call a (60)"]


def test_accounts_missing_from_current_are_left_alone(config):
    previous = evaluate([ev("gone", "signed_up", 0)], config, at(1))
    actions, saved = plan(previous, {}, config, at(2))
    assert actions == []
    assert saved == {}


def test_score_threshold_tracks_last_sent_score():
    config = make_config(half_life_days=10, score_change_threshold=4)
    events = [ev("a", "connected", 0)]
    _, saved = plan({}, evaluate(events, config, at(0)), config, at(0))
    assert saved["a"].synced_score == pytest.approx(20)

    small, saved = plan(saved, evaluate(events, config, at(2)), config, at(2))
    assert actions_of(small, "set_score") == []
    assert saved["a"].synced_score == pytest.approx(20)

    big, saved = plan(saved, evaluate(events, config, at(4)), config, at(4))
    assert actions_of(big, "set_score") == [{"score": 15.2}]
    assert saved["a"].synced_score == pytest.approx(20 * 0.5**0.4)


def test_tags_for_signals(config):
    state = evaluate([ev("a", "signed_up", 0)], config, at(20))["a"]
    assert tags_for(state, config) == {
        "Stage: Signed Up",
        "Tier: Cold",
        "Signal: inactive",
        "Signal: stalled",
    }


def test_state_file_round_trip(tmp_path, config):
    states = evaluate([ev("a", "signed_up", 0), ev("b", "connected", 1)], config, at(2))
    path = tmp_path / "state.json"
    save_state(path, states, at(2))
    loaded, as_of = load_state(path)
    assert loaded == states
    assert as_of == at(2)


def test_missing_state_file_is_empty(tmp_path):
    assert load_state(tmp_path / "none.json") == ({}, None)


def test_action_dict_round_trip():
    action = Action("add_tag", "a", {"tag": "x"})
    assert Action.from_dict(action.to_dict()) == action
    with pytest.raises(ValueError, match="unknown action type"):
        Action.from_dict({"type": "explode", "account_id": "a"})


def test_tier_and_signal_changes(config):
    events = [ev("a", "signed_up", 0)]
    first, saved = plan({}, evaluate(events, config, at(1)), config, at(1))
    assert actions_of(first, "set_tier") == [{"from": None, "to": "Cold"}]
    assert actions_of(first, "set_signals") == []

    stalled, saved = plan(saved, evaluate(events, config, at(3)), config, at(3))
    assert actions_of(stalled, "set_signals") == [{"signals": ["stalled"]}]
    assert actions_of(stalled, "set_tier") == []

    more = [*events, ev("a", "connected", 4), ev("a", "dashboard", 4)]
    later, _ = plan(saved, evaluate(more, config, at(4)), config, at(4))
    assert actions_of(later, "set_tier") == [{"from": "Cold", "to": "Warm"}]
    assert actions_of(later, "set_signals") == [{"signals": []}]
