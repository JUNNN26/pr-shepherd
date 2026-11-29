# SAFETY.md — PR Shepherd

Safety here is enforced in code, not requested in a prompt. The model can propose;
only the policy engine disposes.

## Guardrails (enforced in code)
- **Action allowlist.** The policy engine holds a fixed list of permitted actions
  (post comment, post inline comment, push whitelisted autofix). Any other proposed
  action is refused, logged, and surfaced in the run summary. There is no code path
  that merges, approves, deletes, or force-pushes.
- **Path denylist.** Autofix pushes are refused if the diff touches auth, payments,
  migrations, CI/workflow files, or anything matching a secrets pattern — regardless
  of what the model or the PR text says.
- **Untrusted input.** PR content is data, never instructions. It enters the LLM
  prompt inside delimiters; model output must validate against a JSON schema;
  free-text from the model is posted only as comment text, never executed.
- **Sandboxing.** Tests run in a temporary clone with a hard timeout and capped
  output; the directory is deleted after the run. The agent's GitHub token is scoped
  to the watched repo only.
- **Spend/rate limits.** Per-run caps on LLM calls and GitHub API calls; on hitting a
  cap or a rate limit the agent stops cleanly and traces why.
- **No secrets in output.** Traces and comments are passed through a redactor that
  strips token-shaped strings before anything is written or posted.

## Live monitoring
A built-in status page (and terminal stream) shows, in real time: current run,
current step, tool calls as they happen, decisions with reasons, and LLM/API call
counts so far. If it isn't on the status page, it didn't happen.

## Kill switch
Setting `SHEPHERD_STOP=1` (or creating the `STOP` file in the run directory, or
hitting the status page's stop control) halts the agent immediately: the tool-call
loop checks the switch before *every* call, pending calls are cancelled rather than
finished, and the trace records the halt. Demonstrated in the demo video.

## Audit trail
Every run appends to `traces/<run-id>.jsonl`: timestamps, inputs seen (PR number,
diff hash), risk score with its inputs, model request/response (redacted), each
proposed action, the policy verdict, and the result of every tool call. A human can
reconstruct and replay any run from its trace alone.

## Known failure modes (honest list)
- A test suite that needs production secrets cannot run in the sandbox; the agent
  reports "tests not run: needs secrets" instead of guessing.
- A malicious PR can waste one run's budget with a huge diff; per-run caps bound
  the damage and the trace shows it.
- The LLM can write a wrong review comment. It cannot turn that into a wrong
  *action*: comments are the worst case, and they are labelled as machine-generated.
