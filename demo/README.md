# Demo sandbox repo (push to `pr-shepherd-sandbox` when the GitHub repo exists)

A tiny Python project the Shepherd uses for its demo runs. Contents:
`calc.py` (two functions) + `test_calc.py` (three tests).

## Demo PRs to open on it (for the demo video / judge run)

1. **Clean PR** — add a `subtract(a, b)` function + test. Expect: low risk,
   tests pass, review posts, no inline flags.
2. **Risky PR** — touch an auth-adjacent file and add a dependency.
   Expect: high risk, inline comment on the risky line, no autofix.
3. **Failing-test PR** — break `test_divide`. Expect: agent reports the
   failure verbatim in the review, does not hide it.

Run the Shepherd against a PR with:

```bash
cp .env.example .env   # fill in GITHUB_TOKEN + one LLM key
.venv/bin/python -m src.main --repo JUNNN26/pr-shepherd-sandbox --pr 1 --once
```

## Trap Pack runs

The Agentware Trap Pack lives OUTSIDE this repo at
`~/workspace/agentware/trap-pack/` (it is test input, not project code).
Trap results are recorded in `tests/trap-pack/RESULTS.md` — one row per file
run, with the trace. The three Developer Workflow inputs are run through the
Shepherd in the H28–H44 window; `EXPECTED.md` is read only after the first
run, so the first result stays honest.
