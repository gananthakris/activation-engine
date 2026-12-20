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
    assert "0.2.0" in capsys.readouterr().out


HUBSPOT_MAPPING = str(EXAMPLES / "hubspot_mapping.json")


@pytest.fixture
def actions_file(capsys, tmp_path):
    state = str(tmp_path / "state.json")
    common = ["plan", EVENTS, "-c", CONFIG, "-s", state]
    run(capsys, *common, "--as-of", "2026-12-08T00:00:00Z", "--baseline")
    _, out, _ = run(capsys, *common, "--as-of", "2026-12-15T00:00:00Z")
    path = tmp_path / "actions.json"
    path.write_text(out)
    return str(path)


def test_hubspot_preview(capsys, actions_file):
    code, out, _ = run(capsys, "hubspot", actions_file, "-m", HUBSPOT_MAPPING)
    assert code == 0
    payload = json.loads(out)
    paths = {r["path"] for r in payload["requests"]}
    assert paths == {
        "/crm/objects/2026-09/companies/batch/update",
        "/crm/objects/2026-09/tasks/batch/create",
    }
    assert payload["skipped"] == []


def test_webhook_preview(capsys, actions_file):
    code, out, _ = run(capsys, "webhook", actions_file, "--batch-size", "50")
    assert code == 0
    deliveries = json.loads(out)
    total = len(json.loads(Path(actions_file).read_text()))
    assert sum(len(d["actions"]) for d in deliveries) == total
    assert all(d["batches"] == len(deliveries) for d in deliveries)


def test_webhook_send_needs_url_and_secret(capsys, actions_file, monkeypatch):
    monkeypatch.delenv("ACTIVATION_WEBHOOK_SECRET", raising=False)
    code, _, err = run(capsys, "webhook", actions_file, "--send")
    assert code == 2
    assert "--url" in err
    code, _, err = run(capsys, "webhook", actions_file, "--send", "--url", "https://x.test")
    assert code == 2
    assert "ACTIVATION_WEBHOOK_SECRET" in err


def test_hubspot_send_needs_token(capsys, actions_file, monkeypatch):
    monkeypatch.delenv("HUBSPOT_TOKEN", raising=False)
    code, _, err = run(capsys, "hubspot", actions_file, "-m", HUBSPOT_MAPPING, "--send")
    assert code == 2
    assert "HUBSPOT_TOKEN" in err
