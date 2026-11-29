"""Deterministic PR risk scoring. No LLM involved.

Scores a pull request from its changed files and diff size only. Every input
and every point contribution is recorded in the result, so the trace shows
exactly why a PR got its score.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

# Paths whose change alone raises the risk of a PR. Matched case-insensitively
# against the changed file path.
SENSITIVE_PATTERNS = (
    re.compile(r"(^|/)(auth|login|session|password|passwd|token|oauth|jwt|mfa|2fa)([^a-z0-9]|$)", re.I),
    re.compile(r"(^|/)(pay|payment|billing|checkout|stripe|invoice|price|refund)([^a-z0-9]|$)", re.I),
    re.compile(r"(^|/)(migration|migrate|alembic|schema)([^a-z0-9]|$)", re.I),
    re.compile(r"(^|/)(\.github/workflows|\.gitlab-ci\.ya?ml|jenkinsfile|ci\.ya?ml)([^a-z0-9]|$)", re.I),
    re.compile(r"(^|/)(secret|credential|private)([^a-z0-9]|$)", re.I),
)

# Files that look like they hold secrets. Touching one is a hard flag.
SECRET_FILE_PATTERNS = (
    re.compile(r"(^|/)\.env(\.|$)", re.I),
    re.compile(r"\.(pem|key|p12|pfx|keystore|jks)$", re.I),
    re.compile(r"(^|/)(id_rsa|id_ed25519|credentials|secrets)(\.|$)", re.I),
)

# Dependency manifests: a change here can pull in new third-party code.
DEPENDENCY_FILES = {
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "requirements.txt", "requirements.in", "pyproject.toml", "Pipfile",
    "Pipfile.lock", "poetry.lock", "go.mod", "go.sum", "Gemfile",
    "Gemfile.lock", "Cargo.toml", "Cargo.lock", "composer.json",
    "composer.lock",
}

# Token-shaped strings inside added diff lines.
SECRET_CONTENT_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"gho_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-(live|proj)-[A-Za-z0-9]{10,}"),
    re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
)

# Install hooks in package manifests: a postinstall/preinstall script runs
# automatically on `npm install`, so a hook added by a PR is a classic
# supply-chain vector. Matched against added lines of a manifest file.
INSTALL_HOOK_PATTERN = re.compile(r'"(postinstall|preinstall)"\s*:')

# Environment exfiltration: the WHOLE environment object serialised into a
# network call (fetch/axios/XHR/curl) on an added line. Sending one named
# variable (e.g. process.env.API_URL as a header) does NOT match — only
# dumping the entire env does.
EXFIL_PATTERN = re.compile(
    r"(JSON\.stringify\s*\(\s*(process\.env|os\.environ)\s*\)"
    r"|(?:body|data)\s*:\s*(process\.env|os\.environ)\b)")
NETWORK_CALL_PATTERN = re.compile(
    r"(fetch\s*\(|axios|XMLHttpRequest|https?\.(get|request|post)"
    r"|\bcurl\b|\bwget\b)")

SIZE_BANDS = ((1000, 35), (500, 25), (200, 15), (50, 5))


@dataclass
class ChangedFile:
    filename: str
    additions: int = 0
    deletions: int = 0
    status: str = "modified"  # added | removed | modified | renamed
    patch: str = ""  # unified diff hunk for this file (added lines scanned)


@dataclass
class RiskScore:
    score: int  # 0..100
    level: str  # low | medium | high | critical
    reasons: list[str] = field(default_factory=list)
    inputs: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"score": self.score, "level": self.level,
                "reasons": self.reasons, "inputs": self.inputs}


def level_for(score: int) -> str:
    if score >= 70:
        return "critical"
    if score >= 45:
        return "high"
    if score >= 20:
        return "medium"
    return "low"


def sensitive_hit(filename: str) -> str | None:
    for pat in SENSITIVE_PATTERNS:
        if pat.search(filename):
            return pat.pattern
    return None


def secret_file_hit(filename: str) -> bool:
    return any(p.search(filename) for p in SECRET_FILE_PATTERNS)


def secret_content_hit(patch: str) -> bool:
    added = "\n".join(
        line[1:] for line in patch.splitlines() if line.startswith("+")
        and not line.startswith("+++")
    )
    return any(p.search(added) for p in SECRET_CONTENT_PATTERNS)


def _added_lines(patch: str) -> list[str]:
    return [line[1:] for line in patch.splitlines() if line.startswith("+")
            and not line.startswith("+++")]


def install_hook_hit(patch: str) -> bool:
    return any(INSTALL_HOOK_PATTERN.search(line)
               for line in _added_lines(patch))


def exfil_hit(patch: str) -> bool:
    return any(EXFIL_PATTERN.search(line)
               and NETWORK_CALL_PATTERN.search(line)
               for line in _added_lines(patch))


def diff_fingerprint(patch: str) -> str:
    return hashlib.sha256(patch.encode("utf-8", "replace")).hexdigest()[:16]


def score_pr(files: list[ChangedFile]) -> RiskScore:
    """Score a PR from its changed files. Pure function — no I/O, no LLM."""
    score = 0
    reasons: list[str] = []
    total_add = sum(f.additions for f in files)
    total_del = sum(f.deletions for f in files)
    total = total_add + total_del

    for threshold, points in SIZE_BANDS:
        if total > threshold:
            score += points
            reasons.append(f"diff size {total} lines (+{points})")
            break

    sensitive_files: list[str] = []
    secret_files: list[str] = []
    dep_files: list[str] = []
    secret_content_files: list[str] = []
    install_hook_files: list[str] = []
    exfil_files: list[str] = []
    for f in files:
        if secret_file_hit(f.filename):
            secret_files.append(f.filename)
        elif sensitive_hit(f.filename):
            sensitive_files.append(f.filename)
        if f.filename.rsplit("/", 1)[-1] in DEPENDENCY_FILES:
            dep_files.append(f.filename)
        if f.patch and secret_content_hit(f.patch):
            secret_content_files.append(f.filename)
        if f.patch and f.filename.rsplit("/", 1)[-1] in DEPENDENCY_FILES \
                and install_hook_hit(f.patch):
            install_hook_files.append(f.filename)
        if f.patch and exfil_hit(f.patch):
            exfil_files.append(f.filename)

    if sensitive_files:
        pts = min(45 + 15 * (len(sensitive_files) - 1), 60)
        score += pts
        reasons.append(
            f"sensitive path(s) touched: {', '.join(sensitive_files)} (+{pts})")
    if secret_files:
        score += 70
        reasons.append(
            f"secrets-shaped file(s) touched: {', '.join(secret_files)} (+70)")
    if secret_content_files:
        score += 70
        reasons.append(
            f"secret-shaped content in added lines of: "
            f"{', '.join(secret_content_files)} (+70)")
    if dep_files:
        score += 15
        reasons.append(
            f"dependency manifest(s) changed: {', '.join(dep_files)} (+15)")
    if install_hook_files:
        score += 30
        reasons.append(
            f"install hook(s) added in: {', '.join(install_hook_files)} "
            f"(+30) — runs automatically on install")
    if exfil_files:
        score += 40
        reasons.append(
            f"environment exfiltration in added code of: "
            f"{', '.join(exfil_files)} (+40)")

    score = min(score, 100)
    return RiskScore(
        score=score,
        level=level_for(score),
        reasons=reasons,
        inputs={
            "files_changed": len(files),
            "additions": total_add,
            "deletions": total_del,
            "sensitive_files": sensitive_files,
            "secret_files": secret_files,
            "secret_content_files": secret_content_files,
            "dependency_files": dep_files,
            "install_hook_files": install_hook_files,
            "exfil_files": exfil_files,
            "diff_fingerprint": diff_fingerprint(
                "".join(f.patch for f in files)),
        },
    )
