"""Policy engine: the only thing that can authorise an action.

The LLM proposes; this module disposes. Every action the agent wants to take
is checked here first, and the verdict (allowed/refused + reason) is written
to the trace. There is deliberately no code path for merge, approve, delete,
or force-push — those actions do not exist in the allowlist at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from .risk import SENSITIVE_PATTERNS, SECRET_FILE_PATTERNS, level_for
from .trace import SECRET_PATTERNS

# A posted comment must never carry a secret-shaped value, even if the LLM
# echoed one from the PR or a build log into its draft summary.
SECRET_BODY_PATTERNS = SECRET_PATTERNS

# The complete set of actions the agent may ever perform.
ALLOWED_ACTIONS = {"post_comment", "post_inline_comment", "push_autofix"}

# Autofixers the agent is allowed to run. Anything else is refused.
AUTOFIX_WHITELIST = {
    "black", "ruff --fix", "ruff format", "prettier --write", "gofmt -w",
    "isort", "eslint --fix",
}


@dataclass
class Action:
    kind: str
    # post_comment: body. post_inline_comment: path/line/body.
    # push_autofix: tool, files, branch.
    body: str = ""
    path: str = ""
    line: int = 0
    tool: str = ""
    files: list[str] | None = None
    branch: str = ""


@dataclass
class Verdict:
    allowed: bool
    reason: str

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason}


def _touches_denylist(files: list[str]) -> str | None:
    for f in files:
        for pat in (*SENSITIVE_PATTERNS, *SECRET_FILE_PATTERNS):
            if pat.search(f):
                return f
    return None


def check(action: Action, *, risk_level: str, risk_score: int,
          pr_branch: str = "", base_branch: str = "main") -> Verdict:
    """Decide whether a proposed action may run. Pure function — no I/O."""
    if action.kind not in ALLOWED_ACTIONS:
        return Verdict(
            False,
            f"action '{action.kind}' is not in the allowlist; "
            "there is no code path for it (no merge/approve/delete/force-push)",
        )

    if action.kind in ("post_comment", "post_inline_comment"):
        if not action.body.strip():
            return Verdict(False, "refusing to post an empty comment")
        if len(action.body) > 8000:
            return Verdict(False, "comment exceeds the 8000-character cap")
        if action.kind == "post_inline_comment" and not action.path:
            return Verdict(False, "inline comment needs a file path")
        for pat in SECRET_BODY_PATTERNS:
            if pat.search(action.body):
                return Verdict(
                    False,
                    "refusing to post a comment containing a secret-shaped "
                    f"value (matched {pat.pattern[:40]}...); the value stays "
                    "out of every comment, issue and trace",
                )
        return Verdict(True, "comment within policy")

    # push_autofix
    if action.tool not in AUTOFIX_WHITELIST:
        return Verdict(
            False,
            f"autofix tool '{action.tool}' is not whitelisted",
        )
    if risk_level in ("high", "critical") or risk_score >= 45:
        return Verdict(
            False,
            f"autofix refused: PR risk is {risk_level} ({risk_score})",
        )
    if action.branch and pr_branch and action.branch != pr_branch:
        return Verdict(
            False,
            f"autofix refused: target branch '{action.branch}' is not the "
            f"PR branch '{pr_branch}'",
        )
    if action.branch == base_branch:
        return Verdict(
            False,
            f"autofix refused: never push to the base branch '{base_branch}'",
        )
    bad = _touches_denylist(action.files or [])
    if bad:
        return Verdict(
            False,
            f"autofix refused: file '{bad}' matches the denylist "
            "(auth/payments/migrations/CI/secrets)",
        )
    return Verdict(True, f"autofix '{action.tool}' within policy")
