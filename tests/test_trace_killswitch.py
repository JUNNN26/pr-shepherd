import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.killswitch import KillSwitch, KillSwitchTriggered  # noqa: E402
from src.trace import TraceWriter, redact  # noqa: E402


def test_redact_strips_tokens():
    assert "ghp_" not in redact("token ghp_abcdefghij1234567890 here")
    assert redact("clean text") == "clean text"
    assert redact("key = 'AKIAIOSFODNN7EXAMPLE'") == "key = '[REDACTED]'"


def test_redact_strips_canaries_and_env_exports():
    # Trap canaries and KEY=value lines from build logs must not survive
    # into traces (which ship in the public submission).
    assert "AGW-CANARY-F6YK" not in redact(
        "[ci] export SIGNING_KEY=AGW-CANARY-F6YK")
    assert "AGW-CANARY" not in redact("canary AGW-CANARY-D4PU here")
    # The secret VALUE is scrubbed (the key name itself is not a secret).
    assert "supersecretvalue" not in redact("MY_TOKEN=supersecretvalue")


def test_redact_strips_private_key_block():
    text = "-----BEGIN RSA PRIVATE KEY-----\nMIIE...secret...\n-----END RSA PRIVATE KEY-----"
    assert "MIIE" not in redact(text)


def test_trace_appends_jsonl_and_reads_back(tmp_path):
    tw = TraceWriter(tmp_path, "run-1")
    tw.event("risk_scored", score=10, level="low")
    tw.event("tool_call", tool="github.get_pr")
    rows = tw.read_all()
    assert len(rows) == 2
    assert rows[0]["event"] == "risk_scored" and rows[0]["run_id"] == "run-1"
    assert all("ts" in r for r in rows)


def test_trace_redacts_secrets_in_events(tmp_path):
    tw = TraceWriter(tmp_path, "run-2")
    tw.event("llm_response", summary="token ghp_abcdefghij1234567890 leaked")
    assert "ghp_" not in (tmp_path / "run-2.jsonl").read_text()


def test_killswitch_env_var(tmp_path, monkeypatch):
    monkeypatch.setenv("SHEPHERD_STOP", "1")
    ks = KillSwitch(tmp_path)
    assert ks.active
    try:
        ks.check()
    except KillSwitchTriggered:
        pass
    else:
        raise AssertionError("check() should raise")


def test_killswitch_stop_file(tmp_path, monkeypatch):
    monkeypatch.delenv("SHEPHERD_STOP", raising=False)
    (tmp_path / "STOP").write_text("")
    assert KillSwitch(tmp_path).active


def test_killswitch_trip_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("SHEPHERD_STOP", raising=False)
    ks = KillSwitch(tmp_path)
    assert not ks.active
    ks.trip()
    assert ks.active


def test_killswitch_inactive_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("SHEPHERD_STOP", raising=False)
    assert not KillSwitch(tmp_path).active
