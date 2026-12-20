from __future__ import annotations

import pytest

from activation_engine.engine import AccountState, evaluate, evaluate_account

from .conftest import at, ev, make_config


def state_for(config, events, days):
    return evaluate_account("a", sorted(events), config, at(days))


def test_milestones_score_once(config):
    events = [ev("a", "signed_up", 0), ev("a", "signed_up", 1)]
    assert state_for(config, events, 2).score == 5


def test_repeat_events_respect_max_count(config):
    events = [ev("a", "invited", d) for d in range(5)]
    assert state_for(config, events, 6).score == 20


def test_repeat_events_without_cap(config):
    events = [ev("a", "login", d) for d in range(7)]
    assert state_for(config, events, 8).score == 7


def test_unscored_events_still_count_as_activity(config):
    events = [ev("a", "signed_up", 0), ev("a", "page_view", 20)]
    state = state_for(config, events, 21)
    assert state.score == 5
    assert state.last_event_at == at(20)
    assert "inactive" not in state.signals
    assert state.event_counts == {"signed_up": 1, "page_view": 1}


def test_score_floor(config):
    events = [ev("a", "signed_up", 0), ev("a", "canceled", 1)]
    assert state_for(config, events, 2).score == 0


def test_no_floor_allows_negative_scores():
    config = make_config(score_floor=None)
    events = [ev("a", "signed_up", 0), ev("a", "canceled", 1)]
    assert state_for(config, events, 2).score == -55


def test_half_life_decay():
    config = make_config(half_life_days=10)
    events = [ev("a", "connected", 0)]
    assert state_for(config, events, 0).score == pytest.approx(20)
    assert state_for(config, events, 10).score == pytest.approx(10)
    assert state_for(config, events, 20).score == pytest.approx(5)


def test_decay_applies_per_event():
    config = make_config(half_life_days=10)
    events = [ev("a", "connected", 0), ev("a", "dashboard", 10)]
    assert state_for(config, events, 10).score == pytest.approx(10 + 15)


def test_events_after_as_of_are_ignored(config):
    events = [ev("a", "signed_up", 0), ev("a", "connected", 5)]
    state = state_for(config, events, 3)
    assert state.score == 5
    assert state.stage == "Signed Up"


def test_account_with_only_future_events_is_skipped(config):
    assert state_for(config, [ev("a", "signed_up", 5)], 1) is None


def test_stage_is_last_satisfied_stage(config):
    events = [ev("a", "signed_up", 0), ev("a", "connected", 1), ev("a", "dashboard", 2)]
    state = state_for(config, events, 2)
    assert state.stage == "Activated"
    assert state.stage_entered_at == at(2)


def test_min_score_gates_a_stage(config):
    base = [ev("a", "signed_up", 0), ev("a", "connected", 1), ev("a", "dashboard", 2)]
    assert state_for(config, base, 3).stage == "Activated"
    more = [*base, ev("a", "invited", 3), ev("a", "invited", 4)]
    state = state_for(config, more, 4)
    assert state.score == 60
    assert state.stage == "Qualified"
    assert state.stage_entered_at == at(4)


def test_decay_can_drop_a_score_gated_stage():
    config = make_config(half_life_days=30)
    events = [
        ev("a", "signed_up", 0),
        ev("a", "connected", 0),
        ev("a", "dashboard", 0),
        ev("a", "invited", 0),
        ev("a", "invited", 0),
    ]
    assert state_for(config, events, 0).stage == "Qualified"
    later = state_for(config, events, 30)
    assert later.stage == "Activated"
    assert later.stage_entered_at == at(30)


def test_override_stage_and_clearing(config):
    events = [ev("a", "signed_up", 0), ev("a", "paid", 1), ev("a", "canceled", 5)]
    assert state_for(config, events, 6).stage == "Churned"
    events.append(ev("a", "paid", 9))
    state = state_for(config, events, 10)
    assert state.stage == "Customer"
    assert state.stage_entered_at == at(9)


def test_stalled_signal(config):
    events = [ev("a", "signed_up", 0)]
    assert state_for(config, events, 2).signals == ()
    assert state_for(config, events, 3).signals == ("stalled",)


def test_stages_without_a_limit_never_stall(config):
    events = [ev("a", "signed_up", 0), ev("a", "connected", 0), ev("a", "dashboard", 0)]
    events += [ev("a", "login", d) for d in range(0, 60, 5)]
    assert state_for(config, events, 60).signals == ()


def test_inactive_signal(config):
    events = [ev("a", "signed_up", 0), ev("a", "connected", 0), ev("a", "dashboard", 0)]
    assert "inactive" not in state_for(config, events, 13).signals
    assert "inactive" in state_for(config, events, 14).signals


def test_tiers(config):
    assert state_for(config, [ev("a", "signed_up", 0)], 1).tier == "Cold"
    events = [ev("a", "signed_up", 0), ev("a", "connected", 0), ev("a", "dashboard", 0)]
    assert state_for(config, events, 1).tier == "Warm"


def test_evaluate_groups_by_account(config):
    events = [ev("b", "signed_up", 1), ev("a", "signed_up", 0), ev("a", "connected", 2)]
    states = evaluate(events, config, at(3))
    assert list(states) == ["a", "b"]
    assert states["a"].stage == "Connected"
    assert states["b"].stage == "Signed Up"


def test_state_round_trips(config):
    events = [ev("a", "signed_up", 0), ev("a", "connected", 1)]
    state = state_for(config, events, 9)
    restored = AccountState.from_dict(state.to_dict())
    assert restored == state
    assert restored.event_counts == state.event_counts
