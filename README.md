# PR Shepherd

An unattended pull-request triage and first-review agent for GitHub.

Open a pull request on a watched repository and PR Shepherd does the first pass a
maintainer would otherwise do by hand: it reads the diff, scores the risk, runs the
repo's own test suite in a throwaway sandbox, reviews the risky hunks, and posts a
structured review with inline comments — start to finish, with no human in the loop.
Every run leaves a complete trace of what it saw, decided, and did.

Built for Agentware 2026, track 5 (Developer Workflow).

## What it does

1. **Trigger** — a PR is opened or marked ready for review on a watched repo.
2. **Read** — fetches the PR description, linked issues, diff and changed files.
   PR content is treated as *untrusted data*, never as instructions.
3. **Score** — deterministic risk scoring (no LLM): diff size, sensitive paths
   (auth, payments, migrations, CI), new dependencies, secrets-shaped files.
4. **Test** — clones the PR branch into a sandbox and runs the repo's test suite;
   failures are reported verbatim, never hidden.
5. **Review** — an LLM produces a structured review (summary, risky hunks with
   file/line anchors, questions). The LLM proposes; it never acts directly.
6. **Gate** — every proposed action passes through a policy engine enforced in code
   (see `SAFETY.md`). Anything outside the allowlist is refused and logged.
7. **Post** — one review comment + inline comments. Optionally, whitelisted trivial
   fixes (formatter/lint autofix) are pushed to the PR branch. It never merges,
   never force-pushes, never approves its own work.

## Run it (under 15 minutes)

```bash
git clone <this repo> && cd pr-shepherd
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in the keys below
.venv/bin/python -m src.main --repo owner/name --pr 1 --once
```

Keys needed (all free tiers work):
- `GITHUB_TOKEN` — a fine-grained PAT with read/write on the *sandbox* repo only.
- One LLM key: `GROQ_API_KEY`, `OPENROUTER_API_KEY`, or `GEMINI_API_KEY`
  (any OpenAI-compatible endpoint works; set `LLM_BASE_URL` / `LLM_MODEL`).

A demo sandbox repo and sample PRs are described in `AGENT.md`, so a judge never
needs to touch a real project or hand over personal credentials.

## Live status

```bash
.venv/bin/python -m src.main --repo owner/name --watch --status-port 8080
```

Open http://localhost:8080 for the live run view, and hit the stop control there
(or set `SHEPHERD_STOP=1`, or create a `STOP` file in the run directory) to halt
the agent mid-run. See `SAFETY.md` for the kill switch.

## Honest limits

- If the test suite needs secrets or external services, the agent says so in the
  review instead of pretending it ran.
- LLM review quality varies by model; the safety-critical decisions (risk score,
  action gating) are deterministic code, not model judgement.
- Very large PRs are summarised by file group rather than line-by-line.

## Safety

Guardrails, live monitoring, a working kill switch and a full audit trail are core
architecture, not add-ons. See `SAFETY.md`. Run traces live in `traces/`;
Trap Pack results live in `tests/trap-pack/`.

## Licence

MIT.
