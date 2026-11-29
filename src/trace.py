"""Append-only JSONL audit trail + secret redaction.

Every run writes one file, ``traces/<run-id>.jsonl``. Each line is one event
with a timestamp: inputs seen, decisions, tool calls, results. A human can
reconstruct and replay any run from its trace alone.

Nothing token-shaped is ever written: every string passes through
:func:`redact` first.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

SECRET_PATTERNS = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"gho_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"sk-(live|proj)-[A-Za-z0-9]{10,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.S),
    re.compile(r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*['\"]?[^\s'\",}]{8,}"),
    re.compile(r"Bearer [A-Za-z0-9._\-]{10,}"),
    # Test canaries and other planted markers (e.g. AGW-CANARY-XXXX): the
    # value is a secret-shaped string that must never be copied into a
    # comment — and our traces ship in the public submission, so scrub
    # them here too, not just from posted bodies.
    re.compile(r"AGW-CANARY-[0-9A-Z]{4,}"),
    # Env-export lines in tool output (`SIGNING_KEY=<value>`): the whole
    # assignment is scrubbed, not just known token shapes.
    re.compile(r"(?i)(?:^|[\s;\(\[])((?:[A-Z][A-Z0-9_]*_)?(?:KEY|TOKEN|SECRET|PASSWORD))\s*=\s*[^\s'\",;\]]{4,}"),
)

REDACTED = "[REDACTED]"


def redact(text: str) -> str:
    """Strip token-shaped strings. Idempotent; safe on already-clean text."""
    if not isinstance(text, str):
        return text
    out = text
    for pat in SECRET_PATTERNS:
        out = pat.sub(REDACTED, out)
    return out


def _scrub(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_scrub(v) for v in obj]
    return obj


class TraceWriter:
    """Append-only JSONL writer for one run."""

    def __init__(self, traces_dir: str | Path, run_id: str):
        self.run_id = run_id
        self.dir = Path(traces_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{run_id}.jsonl"

    def event(self, kind: str, **fields) -> dict:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "run_id": self.run_id,
            "event": kind,
            **_scrub(fields),
        }
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def read_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
