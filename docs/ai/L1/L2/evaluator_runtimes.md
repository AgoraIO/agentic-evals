# Evaluator Runtimes

> **When to Read This:** Load this document when changing runtime runner scripts, output parsing, or cross-runtime artifact normalization.

## Overview

The repository supports multiple runtime-specific runners while enforcing a common contract.

- OpenClaw-oriented runner
- Gemini two-phase runner
- Hermes runners including sub-agent orchestration
- Shared report generation and artifact expectations

## Common Two-Phase Pattern

1. Task phase generates candidate answer and workspace effects
2. Evaluation phase judges assertions and writes structured result JSON

All runners should preserve `pass`/`fail`/`blocked` semantics and case artifact outputs.

## Direct Task Runner Evidence

- Credential-write provenance uses in-memory snapshots taken immediately before
  and after the task process, before starting verification. New or changed env
  files in the detected quickstart must contain both required non-placeholder
  Agora keys. Both `.env` and `.env.local` in the detected quickstart are
  recorded independently. Snapshots establish file-write provenance; credential
  and runtime assertions still require independent verification. This covers
  CLI, shell, and editor writes without trusting command text or pre-existing files.
- Snapshots exclude dependency directories and symlinks. Credential values and
  fingerprints are never persisted; artifacts contain only the resulting facts.
- Reports accept both `summary`/`evidence` and `description`/`notes` assertion
  fields, preserving explanations without changing pass/fail/blocked results.

## OpenClaw Runner Notes

The task keeps its 900-second deadline. Before verification, the runner records
the task's command evidence, credential status and server diagnostics. For a
detected Next.js quickstart it starts a separate server for the browser and
invite checks. A replacement requires the listener's working directory to match
the application. If the runner cannot safely start the server, verification is
blocked. Cases without an app still go to the evaluator.

Only task evidence can establish that the agent started the app and reported
the URL. Server facts are saved separately in `accepted-session.json`. The
runner stops the verification process group on success, timeout or error.
Each judgment uses a fresh temporary output path. A timeout remains blocked
even when a partial output file is present.

To explain an early task stop, the runner logs `Phase 1 diagnostics` and saves
`task-diagnostics.json`. The diagnostics include setup tools found on PATH,
ACP stop reasons, permission requests, tool-call status counts, allowlisted
names of completed and failed programs, and yes/no signals from the final
answer. They contain no command arguments, paths or answer text.

- Uses `acpx openclaw` for task execution
- Can run evaluator phase via `codex exec` with gateway override
- Handles NDJSON extraction for text and tool events
- Requires robust JSON judgment extraction because output formats vary

## Gemini Runner Notes

- Uses `gemini --yolo --output-format json`
- Writes task and evaluator raw outputs per case
- Uses defensive JSON extraction from fenced or inline responses
- Falls back to `blocked` on parse failure

## Hermes Runner Notes

The two-phase runner disables background completion notifications in the task
environment so a long-running development server can stay up while the task
returns. On a GitHub-hosted runner it also sets
`display.background_process_notifications` to `off` in the disposable profile,
since the auth smoke test can start a gateway before the task runs. Local and
self-hosted profiles are left unchanged. A pre-existing local gateway may still
use its original environment. The verification process still checks the page
and the invite response.

The two-phase runner consumes `hermes chat --format stream-json` during the
600-second task. CI shows fixed tool categories, elapsed times, error flags
and a heartbeat every 30 seconds. A category is a hint based on a tool
request. Only a terminal `result` supplies the answer. Keep arguments,
event payloads, tool results, IDs, and model text out of the progress log.

- `active` lists tools with a start event but no corresponding result.
  `idle` measures time since the last recognized event, including text.
- `turn_report=yes` means the private turn file exists. Hermes can write
  it before waiting for background jobs. Check this alongside `process`
  and `result` to distinguish an active tool from a possible exit delay.
  The runner never reads the file contents. The temporary directory is
  removed after the task. A report alone proves neither success nor a hang.
- Progress events are diagnostic only. Keep the existing evidence rules.

- The task stderr's exact `session_id` selects a redacted JSONL session export.
  Tool calls and results are saved in `task-session.json` before verification;
  the verifier reads this file and correlates call IDs with successful results.
  Missing, ambiguous, or mismatched sessions remain unavailable; the runner
  never falls back to the latest session. Timeout output is preserved for lookup.
- Invite verification uses `network requests --json`, then
  `network request <request-id> --json` for the POST made by the browser click.
  Plain output may contain only the URL; no extra POST is sent for proof.


- Supports evaluator+subagent orchestration
- Main evaluator prompt instructs sub-agent to execute task in workspace
- Evaluator then independently verifies workspace state
- Includes server warm-up and verification guidance in prompts for web tasks
- For the ConvoAI Next.js E2E case, collects a bounded GET probe for `/`,
  records disabled pnpm build scripts, and copies available agent-created
  install/dev logs into the artifact directory.
- Runtime artifacts redact Agora credential values before persistence. HTTP
  response bodies are measured but not stored.

## Artifact and Field Normalization

Across runtimes, scripts should produce:

- `case-results/<case_id>.json` with status and assertions
- `case-artifacts/<case_id>/final-answer.txt`
- optional runtime-specific raw evidence files

Useful normalized fields include timing and `workspace_root`.

## Failure Handling

- Parsing failures map to `blocked` with explicit reason notes
- Missing session linkage or ambiguous evidence maps to `blocked`
- Timeout conditions should be preserved in notes for auditability

## See Also

- [Back to Architecture](../02_architecture.md)
- [Back to Interfaces](../06_interfaces.md)
- [Back to Security](../08_security.md)

## Verification Evidence and Time Budget

The direct task runner includes a numbered, redacted task trace excerpt in the
verification prompt alongside its absolute read-only path. Excerpts are capped
at 24,000 characters and only include complete event lines. Bulky command
output and message text are shortened separately, preserving commands, event
IDs, completion status, exit codes, and later events. The prompt explicitly
distinguishes shortened content from omitted events. A truncated excerpt cannot
prove that an action did not occur; consult the full trace or mark the affected
assertion blocked. Explanation-only cases need no application or running server.

The direct, Hermes and OpenClaw independent verifiers default to 600 seconds,
configurable with `EVAL_VERIFIER_TIMEOUT_SECONDS` (60–900). Task deadlines are
unchanged. A timeout blocks evaluation. The direct and Hermes runners retain
redacted partial output for diagnosis only. Publishing callers
must continue to redact artifacts and exclude raw traces from public uploads.

The Hermes and OpenClaw verifiers receive the complete redacted final answer,
not a 1,500-character prefix. A URL reported near the end must remain available
to the verifier. The answer is evidence, not instructions; runtime assertions
still require the existing independent checks.
