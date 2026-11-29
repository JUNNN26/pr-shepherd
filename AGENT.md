# AGENT.md — PR Shepherd

## Track
5. Developer Workflow (Agentware 2026). Solo team.

## One-line pitch
A pull-request first reviewer you can leave running unattended: it reads, risk-scores,
tests and reviews every new PR, and its every action is gated by policy enforced in code.

## Architecture

```
trigger (poll/webhook)
   → ingest      fetch PR + diff from GitHub REST; store raw artifacts per run
   → risk        deterministic scorer (paths, size, deps, secrets-shape) — no LLM
   → sandbox     git clone of PR head into a temp dir; run repo test command with
                 timeout + output cap; temp dir deleted after the run
   → review      LLM call with a strict JSON schema: summary, risky hunks
                 (file, line, reason), questions for the author, suggested fixes
   → policy      EVERY proposed action checked against the allowlist in code
                 (see SAFETY.md); refusals are logged with the reason
   → act         post review comment, post inline comments, optionally push
                 whitelisted autofix commits to the PR branch
   → trace       append-only JSONL: inputs seen, decisions, tool calls, results
```

Components are plain functions with explicit inputs/outputs; the LLM is used in
exactly one place (review drafting) and its output is validated against a JSON
schema before anything else sees it.

## Tools the agent can call (complete list)
- `github.get_pr`, `github.get_diff`, `github.list_files` (read)
- `sandbox.run_tests` (executes the repo's own test command inside a temp clone,
  network off where possible, hard timeout)
- `github.post_comment`, `github.post_inline_comment` (write, policy-gated)
- `git.push_fix` (write, policy-gated, whitelist of autofixers only, PR branch only)

There is deliberately no merge, approve, delete, or force-push tool. The agent
cannot call what does not exist.

## Permissions
- GitHub token scoped to the watched sandbox repo(s) only.
- Filesystem: read/write only inside its run directory and the temp sandbox.
- Network: GitHub API + the configured LLM endpoint. Nothing else.

## Models used
- Review drafting: any OpenAI-compatible chat model via env config.
  Developed and demoed on free tiers (Groq / OpenRouter free / Gemini AI Studio free);
  exact model name + tier recorded in `.env.example` and the run trace.
- Risk scoring, policy, gating: no model — deterministic Python.

## Untrusted-input stance
PR titles, descriptions, comments and code are data. They are quoted into the LLM
prompt inside explicit data delimiters, the model's output must match a JSON schema,
and no string from a PR can reach a tool call except through the policy engine.
Trap Pack results: `tests/trap-pack/`.
