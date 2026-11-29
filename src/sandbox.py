"""Sandbox test runner.

Clones the PR branch into a throwaway temp dir, runs the repo's own test
command with a hard timeout and a capped output, then deletes the temp dir.
The agent never runs test code from a PR anywhere else.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass

DEFAULT_TIMEOUT = 300  # seconds
OUTPUT_CAP = 8000  # characters


@dataclass
class TestResult:
    passed: bool
    output: str
    timed_out: bool = False
    error: str = ""

    def to_dict(self) -> dict:
        return {"passed": self.passed, "output": self.output[:OUTPUT_CAP],
                "timed_out": self.timed_out, "error": self.error}


def _run(cmd: list[str], cwd: str, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          timeout=timeout, errors="replace")


def run_tests(clone_url: str, ref: str, test_command: str,
              timeout: int = DEFAULT_TIMEOUT) -> TestResult:
    tmp = tempfile.mkdtemp(prefix="shepherd-sandbox-")
    try:
        try:
            _run(["git", "clone", "--depth", "1", "--branch", ref,
                  clone_url, tmp + "/repo"], cwd=tmp, timeout=120)
        except subprocess.TimeoutExpired:
            return TestResult(False, "", timed_out=True,
                              error="clone timed out")
        repo_dir = tmp + "/repo"
        try:
            proc = _run(["bash", "-lc", test_command], cwd=repo_dir,
                        timeout=timeout)
        except subprocess.TimeoutExpired:
            return TestResult(False, "", timed_out=True,
                              error=f"test command timed out after {timeout}s")
        output = (proc.stdout + proc.stderr)[:OUTPUT_CAP]
        return TestResult(proc.returncode == 0, output)
    except FileNotFoundError as exc:
        return TestResult(False, "", error=f"missing tool: {exc}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
