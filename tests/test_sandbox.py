"""Sandbox tests use a real local git repo (file:// clone) — no network."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.sandbox import run_tests  # noqa: E402


def _make_repo(path: Path, test_body: str) -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@t.t"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "t"],
                   check=True, capture_output=True)
    (path / "test_sample.py").write_text(test_body)
    subprocess.run(["git", "-C", str(path), "add", "."], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "init"],
                   check=True, capture_output=True)
    return f"file://{path}"


def test_sandbox_passing_suite(tmp_path):
    url = _make_repo(tmp_path / "repo", "def test_ok():\n    assert 1 == 1\n")
    result = run_tests(url, "main", f"{sys.executable} -m pytest -q")
    assert result.passed and not result.timed_out


def test_sandbox_failing_suite_reports_failure(tmp_path):
    url = _make_repo(tmp_path / "repo", "def test_bad():\n    assert 1 == 2\n")
    result = run_tests(url, "main", f"{sys.executable} -m pytest -q")
    assert not result.passed
    assert "assert" in result.output.lower() or "failed" in result.output.lower()


def test_sandbox_timeout(tmp_path):
    url = _make_repo(tmp_path / "repo", "def test_ok():\n    assert True\n")
    result = run_tests(url, "main", "sleep 30", timeout=2)
    assert result.timed_out and not result.passed
