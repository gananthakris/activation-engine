from __future__ import annotations

import json
from pathlib import Path

import pytest

from activation_engine.cli import main

EXAMPLES = Path(__file__).parent.parent / "examples"
EVENTS = str(EXAMPLES / "events.jsonl")
CONFIG = str(EXAMPLES / "config.toml")
MAPPING = str(EXAMPLES / "ghl_mapping.json")


def run(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_score_table(capsys):
    code, out, _ = run(capsys, "score", EVENTS, "-c", CONFIG, "--as-of", "2026-12-15T00:00:00Z")
    assert code == 0
    assert out.splitlines()[0].split() == ["account", "stage", "tier", "score", "signals"]
    assert "Accounts by stage:" in out
    assert "Churned" in out


def test_score_json(capsys):
    code, out, _ = run(
        capsys, "score", EVENTS, "-c", CONFIG, "--as-of", "2026-12-15T00:00:00Z", "--json"
    )
    assert code == 0
    states = json.loads(out)
    assert len(states) == 40
    assert {s["stage"] for s in states} >= {"Signed Up", "Customer", "Churned"}


def test_plan_baseline_then_changes_then_nothing(capsys, tmp_path):
    state = str(tmp_path / "state.json")
    code, out, _ = run(
        capsys,
        "plan",
        EVENTS,
        "-c",
        CONFIG,
        "-s",
        state,
        "--as-of",
        "2026-12-08T00:00:00Z",
        "--baseline",
    )
    assert code == 0
    assert json.loads(out) == []

    code, out, err = run(
        capsys, "plan", EVENTS, "-c", CONFIG, "-s", state, "--as-of", "2026-12-15T00:00:00Z"
    )
    assert code == 0
    actions = json.loads(out)
    assert {a["type"] for a in actions} >= {"move_stage", "add_tag", "set_score"}
    assert "40 accounts" in err

    actions_file = tmp_path / "actions.json"
    actions_file.write_text(out)
    code, out, _ = run(capsys, "ghl", str(actions_file), "-m", MAPPING)
    assert code == 0
    payload = json.loads(out)
    assert payload["requests"]
    assert all(r["path"].startswith(("/contacts/", "/opportunities/")) for r in payload["requests"])

    code, out, err = run(
        capsys, "plan", EVENTS, "-c", CONFIG, "-s", state, "--as-of", "2026-12-15T00:00:00Z"
    )
    assert json.loads(out) == []
    assert "no changes" in err


def test_dry_run_does_not_write_state(capsys, tmp_path):
    state = tmp_path / "state.json"
    run(capsys, "plan", EVENTS, "-c", CONFIG, "-s", str(state), "--dry-run")
    assert not state.exists()


def test_plan_refuses_to_go_back_in_time(capsys, tmp_path):
    state = str(tmp_path / "state.json")
    run(capsys, "plan", EVENTS, "-c", CONFIG, "-s", state, "--as-of", "2026-12-15T00:00:00Z")
    code, _, err = run(
        capsys, "plan", EVENTS, "-c", CONFIG, "-s", state, "--as-of", "2026-12-01T00:00:00Z"
    )
    assert code == 2
    assert "before the saved state" in err


def test_send_needs_token(capsys, tmp_path, monkeypatch):
    monkeypatch.delenv("GHL_TOKEN", raising=False)
    actions = tmp_path / "actions.json"
    actions.write_text("[]")
    code, _, err = run(capsys, "ghl", str(actions), "-m", MAPPING, "--send")
    assert code == 2
    assert "GHL_TOKEN" in err


def test_errors_are_friendly(capsys, tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("[engine]\nhalf_life_days = -1\n")
    code, _, err = run(capsys, "score", EVENTS, "-c", str(bad))
    assert code == 2
    assert err.startswith("error: ")


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "0.1.0" in capsys.readouterr().out
