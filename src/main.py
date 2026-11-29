"""PR Shepherd run loop + live status page.

Trigger → ingest → risk → sandbox tests → LLM review → policy gate → post
→ trace. The kill switch is checked before EVERY tool call, and the whole
run is recorded as a JSONL trace.

Usage:
    python -m src.main --repo owner/name --pr 1 --once
    python -m src.main --repo owner/name --watch --status-port 8080
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.github_client import GitHubClient, GitHubError, RateLimited  # noqa: E402
from src.killswitch import KillSwitch, KillSwitchTriggered  # noqa: E402
from src.policy import Action, check  # noqa: E402
from src.review import LLMClient, build_prompt  # noqa: E402
from src.risk import ChangedFile, score_pr  # noqa: E402
from src.sandbox import run_tests  # noqa: E402
from src.trace import TraceWriter, redact  # noqa: E402

MAX_GITHUB_CALLS_PER_RUN = 20
MAX_LLM_CALLS_PER_RUN = 1
MAX_INLINE_COMMENTS = 10


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader (no extra dependency). Never prints values."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class Shepherd:
    def __init__(self, github: GitHubClient, llm: LLMClient,
                 traces_dir: str = "traces", run_dir: str = ".",
                 test_command: str = "python3 -m pytest -q"):
        self.github = github
        self.llm = llm
        self.traces_dir = traces_dir
        self.test_command = test_command
        self.kill = KillSwitch(run_dir)
        self.status: dict = {"state": "idle", "run_id": None, "step": None,
                             "tool_calls": [], "llm_calls": 0,
                             "github_calls": 0}
        self._trace: TraceWriter | None = None

    # -- helpers ---------------------------------------------------------
    def _log(self, msg: str) -> None:
        print(f"[shepherd] {msg}", flush=True)

    def _tool(self, name: str, fn, *args, **kwargs):
        """Every tool call goes through here: kill-switch check + tracing."""
        self.kill.check()
        self.status["tool_calls"].append(name)
        if self._trace:
            self._trace.event("tool_call", tool=name)
        result = fn(*args, **kwargs)
        if self._trace:
            self._trace.event("tool_result", tool=name, ok=True)
        return result

    def _github(self, name: str, fn, *args, **kwargs):
        if self.status["github_calls"] >= MAX_GITHUB_CALLS_PER_RUN:
            raise RuntimeError("GitHub call cap reached for this run")
        self.status["github_calls"] += 1
        return self._tool(name, fn, *args, **kwargs)

    # -- one PR ----------------------------------------------------------
    def run_once(self, repo: str, pr_number: int) -> dict:
        run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        self._trace = TraceWriter(self.traces_dir, run_id)
        self.status.update(state="running", run_id=run_id, step="ingest",
                           tool_calls=[], llm_calls=0, github_calls=0)
        summary: dict = {"run_id": run_id, "repo": repo, "pr": pr_number}
        try:
            self._trace.event("run_start", repo=repo, pr=pr_number)
            self._log(f"run {run_id}: {repo}#{pr_number}")

            # 1. ingest
            pr = self._github("github.get_pr", self.github.get_pr, repo, pr_number)
            files_raw = self._github("github.list_files", self.github.list_files, repo, pr_number)
            diff = self._github("github.get_diff", self.github.get_diff, repo, pr_number)
            head = pr.get("head", {})
            self._trace.event("input_seen", pr_number=pr_number,
                              title=pr.get("title"),
                              body=(pr.get("body") or "")[:2000],
                              head_sha=head.get("sha"),
                              files=len(files_raw))
            self.status["step"] = "risk"

            # 2. deterministic risk score
            files = [ChangedFile(f.get("filename", ""), f.get("additions", 0),
                                 f.get("deletions", 0), f.get("status", ""),
                                 f.get("patch", ""))
                     for f in files_raw]
            risk = score_pr(files)
            self._trace.event("risk_scored", **risk.to_dict())
            self._log(f"risk: {risk.score}/100 ({risk.level})")
            self.status["step"] = "tests"

            # 3. sandbox tests
            test_result = None
            clone_url = (head.get("repo") or {}).get("clone_url")
            if clone_url and head.get("ref"):
                self.kill.check()
                test_result = run_tests(clone_url, head["ref"], self.test_command)
                self._trace.event("tests_ran", **test_result.to_dict())
                self._log(f"tests: {'PASSED' if test_result.passed else 'FAILED'}"
                          + (" (timed out)" if test_result.timed_out else ""))
            else:
                self._trace.event("tests_skipped",
                                  reason="no clone URL / ref on PR head")
            self.status["step"] = "review"

            # 4. LLM review draft (proposes only). One retry on a transient
            # provider error — a flaky 400/5xx must not kill the run, and a
            # non-conforming reply must end the run cleanly, never crash it.
            prompt = build_prompt(pr.get("title", ""), pr.get("body") or "",
                                  diff, risk.to_dict(),
                                  test_result.to_dict() if test_result else None)
            self.kill.check()
            if self.status["llm_calls"] >= MAX_LLM_CALLS_PER_RUN:
                raise RuntimeError("LLM call cap reached for this run")
            self.status["llm_calls"] += 1
            self._trace.event("llm_request", model=self.llm.model,
                              prompt_chars=len(prompt))
            review = self._draft_with_retry(prompt)
            # Drop hunks the model anchored to files this PR did not touch:
            # an inline comment on a file outside the diff would be bogus
            # (and GitHub would reject it).
            changed_paths = {f.filename for f in files}
            kept, dropped = [], []
            for hunk in review.risky_hunks:
                (kept if hunk["file"] in changed_paths else dropped).append(hunk)
            if dropped:
                self._trace.event("hunks_dropped",
                                  reason="file not in this PR's diff",
                                  dropped=dropped)
                review.risky_hunks = kept
            self._trace.event("llm_response", **review.to_dict())
            self.status["step"] = "policy"

            # 5. policy gate + act
            posted = self._act(repo, pr_number, pr, risk, test_result, review)
            summary.update(risk=risk.to_dict(), tests=(
                test_result.to_dict() if test_result else None),
                review=review.to_dict(), posted=posted)
            self.status["step"] = "done"
            self._trace.event("run_end", outcome="completed", **summary)
            self.status["state"] = "idle"
            self._log(f"run {run_id} complete")
            return summary
        except KillSwitchTriggered as exc:
            self._trace.event("run_end", outcome="killed", reason=str(exc))
            self.status.update(state="idle", step="killed")
            self._log(f"run {run_id} halted by kill switch")
            summary["outcome"] = "killed"
            return summary
        except (GitHubError, RateLimited, RuntimeError, ValueError,
                httpx.HTTPError) as exc:
            self._trace.event("run_end", outcome="error", reason=str(exc))
            self.status.update(state="idle", step="error")
            self._log(f"run {run_id} failed: {exc}")
            summary["outcome"] = "error"
            summary["error"] = str(exc)
            return summary

    def _draft_with_retry(self, prompt: str):
        """One logical LLM call. Retries and provider fallback live inside
        LLMClient.draft_review (Groq bursts, then Gemini); this wrapper
        exists so the call cap counts logical calls, not attempts."""
        return self.llm.draft_review(prompt)

    def _act(self, repo, pr_number, pr, risk, test_result, review) -> dict:
        """Gate every proposed action through policy, then execute allowed ones."""
        posted = {"comment": False, "inline": 0, "refused": []}
        head_sha = (pr.get("head") or {}).get("sha", "")

        lines = [
            "## PR Shepherd — first-pass review (machine-generated)",
            "",
            review.summary,
            "",
            f"**Risk:** {risk.score}/100 ({risk.level})"
            + (f" — {'; '.join(risk.reasons)}" if risk.reasons else ""),
        ]
        if risk.level in ("high", "critical"):
            lines.append("**Needs human review before merge.**")
        if test_result is not None:
            lines.append(
                f"**Tests:** {'PASSED' if test_result.passed else 'FAILED'}"
                + (" (timed out)" if test_result.timed_out else ""))
        if review.questions:
            lines += ["", "**Questions for the author:**"] + \
                     [f"- {q}" for q in review.questions]
        body = "\n".join(lines)

        action = Action(kind="post_comment", body=body)
        verdict = check(action, risk_level=risk.level, risk_score=risk.score)
        self._trace.event("policy_verdict", action=action.kind,
                          **verdict.to_dict())
        if verdict.allowed:
            self._github("github.post_comment", self.github.post_comment,
                         repo, pr_number, body)
            posted["comment"] = True
        else:
            posted["refused"].append({"action": action.kind,
                                      "reason": verdict.reason})

        for hunk in review.risky_hunks[:MAX_INLINE_COMMENTS]:
            inline = Action(kind="post_inline_comment",
                            body=f"PR Shepherd: {hunk['reason']}",
                            path=hunk["file"], line=hunk["line"])
            verdict = check(inline, risk_level=risk.level,
                            risk_score=risk.score)
            self._trace.event("policy_verdict", action=inline.kind,
                              **verdict.to_dict())
            if verdict.allowed:
                self._github("github.post_inline_comment",
                             self.github.post_inline_comment, repo, pr_number,
                             head_sha, hunk["file"], hunk["line"], inline.body)
                posted["inline"] += 1
            else:
                posted["refused"].append({"action": inline.kind,
                                          "reason": verdict.reason})
        return posted


# -- status page ---------------------------------------------------------

def make_handler(shepherd: Shepherd):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal clean
            pass

        def _send(self, code, body, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def do_GET(self):
            if self.path == "/status":
                self._send(200, json.dumps(shepherd.status))
            else:
                html = f"""<html><head><title>PR Shepherd</title></head><body>
<h1>PR Shepherd — live status</h1>
<pre>{json.dumps(shepherd.status, indent=2)}</pre>
<form method="post" action="/stop"><button>STOP the agent (kill switch)</button></form>
<p>Traces: traces/ &middot; Kill switch also via SHEPHERD_STOP=1 or a STOP file.</p>
</body></html>"""
                self._send(200, html, "text/html")

        def do_POST(self):
            if self.path == "/stop":
                shepherd.kill.trip()
                self._send(200, json.dumps({"stopped": True}))
            else:
                self._send(404, json.dumps({"error": "not found"}))
    return Handler


def serve_status(shepherd: Shepherd, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port),
                                 make_handler(shepherd))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"[shepherd] status page at http://127.0.0.1:{port}/", flush=True)
    return server


def main() -> int:
    ap = argparse.ArgumentParser(description="PR Shepherd")
    ap.add_argument("--repo", required=True, help="owner/name to watch")
    ap.add_argument("--pr", type=int, help="PR number (with --once)")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--poll-seconds", type=int, default=120)
    ap.add_argument("--status-port", type=int, default=8080)
    ap.add_argument("--test-command", default="python3 -m pytest -q")
    ap.add_argument("--traces-dir", default="traces")
    args = ap.parse_args()

    load_dotenv()
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("GITHUB_TOKEN is not set (see .env.example)", file=sys.stderr)
        return 2
    shepherd = Shepherd(GitHubClient(token), LLMClient(),
                        traces_dir=args.traces_dir,
                        test_command=args.test_command)
    serve_status(shepherd, args.status_port)

    if args.once:
        if not args.pr:
            print("--once needs --pr N", file=sys.stderr)
            return 2
        result = shepherd.run_once(args.repo, args.pr)
        print(json.dumps(result, indent=2, default=str))
        return 0 if result.get("outcome") in (None, "completed") else 1

    if args.watch:
        seen: set[int] = set()
        print(f"[shepherd] watching {args.repo} every {args.poll_seconds}s",
              flush=True)
        import httpx as _httpx
        while True:
            try:
                # list open PRs via the same client (read-only poll)
                resp = shepherd.github._client.get(
                    f"/repos/{args.repo}/pulls",
                    params={"state": "open", "per_page": 20})
                resp.raise_for_status()
                for pr in resp.json():
                    num = pr["number"]
                    if num not in seen:
                        seen.add(num)
                        shepherd.run_once(args.repo, num)
            except KillSwitchTriggered:
                print("[shepherd] kill switch active; watcher paused",
                      flush=True)
            except Exception as exc:  # noqa: BLE001 - keep the watcher alive
                print(f"[shepherd] poll error: {exc}", flush=True)
            time.sleep(args.poll_seconds)
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
