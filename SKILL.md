---
name: fanout-build
description: Split a large task - app build, refactor, docs set, dataset or migration, research audit, test suite - into independent temporary Qoder chat sessions, fold each worker's on-disk handoff back into the main chat, then archive the sessions. Use for multi-part work that keeps hitting the context limit, or when the user says "split this into sessions".
---

# Fan-out build

## Overview

Run one large task as N short-lived Qoder conversations instead of one long one. The
main chat keeps only the plan and a per-wave digest; every deliverable moves between
sessions as a file on disk (or a structured `ANSWER:` field), never as chat text. Code
is one shape: docs sets, datasets, migrations, audits and research sweeps run on the same
machinery, where the win is compression — a worker reads 200 pages, returns 400 bytes.

## Core invariant

**Files are the transport, transcripts are not.** `read_chat_session` is a bounded window
(≤5 turns, ≤8000 chars per item, tool output off by default): folding code through chat loses
bytes and burns the context you were trying to save. Each worker writes its deliverable into the
project plus a 5-field handoff file; the main session reads the digest (1–3 KB per wave).

**The board is the interface.** `watch.py up` right after `init`, its tab kept open in Qoder's
in-app browser all run: progress facts go to the board, not to chat, so nobody opens a
sub-session to ask how far a worker got.

**Never build your own board.** `watch.py` + `monitor.html` are the only UI a run gets: no
`dashboard.html` in the run dir, no `file://` page, no Chrome or any external browser. `up` prints
the `node_repl` lines that open the in-app tab and names a hand-rolled board it finds. A written page
is a snapshot; the served one polls live. A server that will not start is `down` then `up` with
`monitor.log` read and `state` printed — never a reason to hand-write one.

FAN OUT ONLY WHEN the work is ≥3 units that each own disjoint outputs. For 1–2 units, or anything needing tight back-and-forth, use `Agent` subagents
— same context saving, no session lifecycle, cheaper.

## The loop

Work from the project root — every `fan.py` subcommand finds `.fanout/` by walking up from
the cwd, so `--root` is optional and the run defaults to `.fanout/latest`. Engine: `python -I
"$SKILL_DIR/scripts/fan.py"`; `watch.py` and `hosts.py` sit beside it.
`$SKILL_DIR` is the directory holding this SKILL.md — `~/.qoder/skills/fanout-build` for a Qoder user
install, `<project>/.claude/skills/fanout-build` for a project one; resolve it once and reuse it
(PowerShell: `$SKILL_DIR = "$env:USERPROFILE\.qoder\skills\fanout-build"`).

1. **init** — `fan.py init --name app --kind code --max-parallel 4 [--out-dir out]`
   `--kind` picks the brief template and the acceptance rules (see Task kinds). Creates
   `.fanout/<run>/` (`brief.md`, `tasks/`, `handoff/`, `run.json`), prints the run id,
   points `.fanout/latest` at it. Add `--workspace-id <id from list_workspaces>` so children
   share roots; unbound sessions get their own folder and still work, because prompt paths are
   absolute. Then `watch.py up`; paste its `node_repl` lines — the tab opens in Qoder's in-app
   browser, never an external one.
2. **brief** — fill `.fanout/<run>/brief.md`: stack with pinned versions, directory map, the
   interfaces that cross task boundaries (signatures, routes, schemas, env names), the do-not-touch
   list, the verify command. Name the skills a worker must load for the
   stack it touches, so children route instead of inventing.
3. **split** — one `fan.py task --id T01 --title … --deps T00 --owns src/a.py,src/b.py
   --spec-file specs/t01.md --accept "pytest tests/test_a.py green" --verify "pytest -q tests/test_a.py"`
   per unit: `--accept` is brief prose, `--verify` is the command the engine runs. Non-code units use `--writes`,
   or `--deliverable 03-churn.md` to claim one file inside `--out-dir`, and `--kind answer` for a verdict. Then `fan.py plan`
   computes waves and refuses overlapping ownership (`COLLISION`) and cycles — fix every collision
   before dispatch; two workers on one file silently overwrite each other.
4. **dispatch** — `fan.py next` lists ready tasks inside the budget. Per task
   `fan.py dispatch --task T01` prints the child prompt (~1 KB) and the exact
   `create_chat_session` arguments; call it with `callbackMode: "supervise"`, then
   `fan.py sent --task T01 --session <returned sessionId>`. The emitted `title` (≤34 chars, id
   first, no ellipsis) makes a worker findable by what it builds — pass it verbatim; retitle
   mid-run with `fan.py rename-args` (`sessions` shows title + id). Send one wave; do not start
   wave N+1 before wave N is folded.
5. **supervise** — callbacks arrive for turn completion, permission prompts and worker
   questions. Push each into the board instead of narrating it:
   `watch.py emit --task T01 --kind attention --text "<what it asks>"`.
   `needs_attention` → `read_chat_session` only for the exact text you need to act on →
   `respond_chat_session_interaction` with the `interactionRef` from the callback.
   Missing or stale callback → one `wait_chat_sessions timeoutMs: 0` snapshot (≤8 ids),
   then a `turn` line per reply — never a poll loop; each snapshot costs context.
6. **close each worker** — `fan.py done --task T01` parses the handoff and runs the
   task's `--verify` gate (the run default from `init --verify` if the task has none). It exits 1
   when the handoff has no `STATUS:` line — how a narrating worker gets caught. A red gate
   demotes the close to `partial` and exits 0: the handoff parsed, the verdict is the status. A green close stores `verify_state`, `verified_at` and a
   `path:mtime:size` fingerprint of `FILES:`: a claim about that moment, not about the fold. A worker that
   stalled: `fan.py fail --task T01 --reason …` then re-dispatch with the reason appended.
7. **fold** — `fan.py fold --wave 0 --done-only` prints and writes `FOLD.md`: per-task status,
   summary, files, verify result, every `FOLLOWUP:` line. Before any of that reaches the main chat it **re-runs every `done`/`partial`
   task's gate** and rebuilds each digest from the fresh run, so a verify token and its captured
   output cannot describe two different moments. Green at close and red now is `DRIFT`: fold prints
   why, refuses the digest and exits 1 without writing `FOLD.md`.
   Fix or re-dispatch, then `--allow-drift` folds with the drift recorded; `--skip-reverify` when a
   gate is expensive and you just ran it by hand. Moves that still verify green report as `MOVED
   AFTER CLOSE`, never refused. Integrate the seams here, run the global verify, then `fan.py fold`
   the next wave — the only step touching the main context, ~3 KB because detail stays in the
   handoffs.
8. **archive** — `fan.py archive-args` prints ready `manage_app_setting` invocations
   (`chat.sessions` / `archive`, ≤50 ids per call), after `watch.py down` and closing the board
   tab. It stops their runs; history stays recoverable. Then `fan.py doctor` (WARNs a stale green, fails a missing
   deliverable) and report the digest.
9. **permanent delete is the user's** — the agent route is blocked
   (`chat.sessions delete` → `available:false`, and Settings → Archived → delete
   results is human-only). Tell the user: Settings → Archived → filter → delete, or the
   session menu → Permanently delete.

## Hosts

The loop is host-independent: steps 1–3 and 6–8 (`init`/`brief`/`split`/`done`/`fold`/`archive`) are
the same commands on Qoder Desktop, the `qoder` CLI, Claude Code and Cursor — deliverables move as
files. Only dispatch, follow-up, stop and title change differ, and `scripts/hosts.py` is that adapter:
`detect` `verify` `build` `launch` `reap` `chase` `stop` `selftest`; exit 0 ok · 1 verify/assert fail
· 2 host binary absent · 3 no run/task. `--host auto` tries qoder (ready only with
`FANOUT_QODER_MCP=1`), qodercli, claude, cursor, mock.

Qoder = the MCP path below: `build`/`launch` print the `create_chat_session` args and start nothing.
`qodercli`/`claude`/`cursor` = one detached headless child per task (`-p`, prompt on **stdin**, result
JSON in `.fanout/<run>/logs/`): `reap`/`chase`/`stop` take over the three MCP call
sites, and nothing renames or archives a CLI child — its transcript is already a file.

A CLI child cannot answer a permission prompt, so it needs pre-granted scoped permission:
`--permission-mode accept_edits --allowed-tools …` (qodercli), `--permission-mode acceptEdits
--permission-prompts none --allowedTools …` (claude: denies rather than hangs), `--always-approve`
only under `--force` (cursor, `unverified`). A flag the probe did not see is dropped, never guessed:
`verify` runs `<bin> --help` first, and `detect` printing `ready=no` where no binary exists is
correct. Permanent delete stays a human action everywhere. Runbook:
[references/hosts.md](references/hosts.md).

## Monitor board

`watch.py` serves one face + jar per worker session out of `.fanout/<run>/`: app name, waves,
counts, feed, owed calls
that clear when made (`up url state status emit serve check down`). Percents come from fan.py state alone — `done` is the only 100,
in-flight never passes 97 — and `emit` is display-only, so a card goes stale, never green on a
lie. `dispatch` puts the report rule in every child prompt: workers `emit` their own ack/turn/report
lines, so the feed fills without relaying. `state`/`status` (alias)
print the same board as text with no server — how the orchestrator reads progress when it owes a
reply; `check` fails if this section or the reference drifts off code. Launch, report kinds, lifecycle, the HTTP surface (`/`, `/api/state`,
`/healthz`): [references/monitor.md](references/monitor.md).

## Task kinds

`--kind` at init, per-task override available. Nothing else about the shape changes.

| kind | brief template enforces | worker ships | doctor requires |
| --- | --- | --- | --- |
| `code` | stack, layout, interfaces, verify cmd | files in the tree | `FILES` entries exist on disk |
| `doc` | shape, voice, cross-reference rules | section files under `--out-dir` | non-empty `FILES` |
| `research` | evidence rules, return shape | notes file + verdict | non-empty `ANSWER` |
| `data` | schema, io, rules, assert script | output files | non-empty `FILES` |
| `answer` | question, return shape | the verdict only | non-empty `ANSWER` |

Worked splits per kind with their wave shapes: [references/kinds.md](references/kinds.md).

## Split rules

- `--owns` sets must be disjoint; shared files belong to the integrator in the main chat.
- A worker that needs a file outside its ownership writes the exact edit under `NOTES:`
  in its handoff and does not touch the file.
- Cross-task interfaces live in `brief.md` before dispatch, not discovered mid-run.
- One mutation-heavy task per shared resource (DB migrations, lockfile, router table).
- Specs ≤20 KB; a worker gets a pointer to `tasks/T01.md`, not pasted text.
- One numeric cap per dimension: "≤200 lines" plus "15 real probes" collides and the worker ships
  dense unreadable code to satisfy both — cap the count, let the lines float.
- Never let a worker create sessions: the prompt forbids it and
  `chatSession.nestedDelegationEnabled` is `writable:false`. Agents cannot change a permission mode
  (`setPermissionMode` is not executable), so a prompt arrives as `needs_attention`.

## Growing mid-run

Plans are wrong on the big ones and the loop absorbs that without a re-init: `fan.py task` adds a
unit after dispatch (ownership checks against the whole run, waves recompute from `deps`), then
`fan.py scale --max-parallel N --why "…"` moves the budget — init's value is a starting budget, not a
ceiling, and `next` prints the scale command on every `queued … (over maxParallel=N)` line.
Widen when a `NOTES:` says the unit is bigger than scoped, or after a `blocked` worker: re-dispatch
it as two narrower tasks carrying its failure reason. Shapes, triggers, quota:
[references/grow.md](references/grow.md).

## Tool contract (verified live 2026-12-28)

Schemas, error codes, polling notes: [references/api.md](references/api.md).

| Tool | Required | Returns / gotcha |
| --- | --- | --- |
| `create_chat_session` | `prompt` (≤40 000), `callbackMode:"supervise"` | `{sessionId}` only — no `sessionRef`; omit `workspaceId` to inherit the location |
| `list_chat_sessions` | none | `sessions[].sessionId/sessionRef/runtimeState/archived`; first call may throw `STALE_CURSOR` → restart unpaged |
| `wait_chat_sessions` | `sessionIds` ≤8, `timeoutMs` ≤60 000 | `outcome`, `runtimeState`, `lastAssistantText` |
| `read_chat_session` | `sessionId` | bounded window; set `includeToolOutputs:true` only for forensics |
| `respond_chat_session_interaction` | `interactionRef`, `type` | `allow`/`deny` or `indexedAnswers` |
| `stop_chat_session` | `sessionId` | `canceled`/`interrupted`/`idle` |
| `manage_app_setting` → `chat.sessions`/`archive` | `params.sessionIds` ≤50 | one `archived`/`failed`/`skipped` per id; skips the calling session and its owner |
| `watch.py emit` | `--task --kind --text` | appends `.fanout/<run>/monitor.jsonl`; rejects an id the run does not have |
| `watch.py state` | none | text board from the run files, no server needed; `--json` for the payload |

## Failure modes

| Symptom | Cause and move |
| --- | --- |
| Worker replied but no handoff file | It answered in chat. `read_chat_session`, then `send_message_to_chat_session`: "write the handoff to <abs path>, STATUS line required". |
| `done` exits 1 "no parseable handoff" | It narrated, or wrote a relative path. Re-dispatch with the absolute path verbatim. |
| Two workers changed one file | Missing `--owns`; `fan.py plan` catches it up front. Fix by hand, then `fan.py mark --task … --status partial`. |
| Green at close, red at fold, or a handoff `file:line` that no longer matches | The tree moved after the worker stopped — normal when a live session shares it. `fold` reports `DRIFT`, `doctor` WARNs stale-green; fix or re-dispatch, then `--allow-drift`. For a dead line number, re-locate by grep and require anchor text in `NOTES:`. |
| No completion callback | Best-effort. One `wait_chat_sessions timeoutMs:0`; `running` with `pendingInteractionCount>0` means it waits on your answer — read and respond. |
| `answer` worker wrote prose in chat, no `ANSWER:` | `fan.py done` accepts it, `doctor` fails the run. Send `send_message_to_chat_session`: "rewrite the handoff with an ANSWER line". |
| Peer device offline | Archive/stop fail; do not fall back to another device. Report and retry after reconnect. |

## Limits

- The fingerprint covers only the task's own `FILES:` — a downstream edit to a dependency is caught
  by the gate re-run, not the hash — and is `path:mtime:size`, not content: a same-size rewrite in the
  same second slips it.
- Archive is reversible only by the user; `restore` is not agent-executable.
- Children inherit the parent's model; `model` needs an exact `modelKey` from
  `chat.sessions/getModels` and fails rather than falling back.
- Parallelism costs quota: each worker is a full conversation. Start at 4; raise it with
  `fan.py scale` to the units actually ready, never to a number that looks ambitious.
- The board is loopback-only and read-only, one server per run (`monitor.json` pidfile);
  `log.jsonl` stays the ground truth.

## Validation

```bash
python -I "$SKILL_DIR/scripts/fan.py" selftest     # fail=0 is green
python -I "$SKILL_DIR/scripts/hosts.py" selftest   # + watch.py check, jar.py: fail=0 is green
python tools/check_repo.py
```

## Resources

- [scripts/fan.py](scripts/fan.py) — run state, waves, child prompts, fold digest, archive batches. [scripts/watch.py](scripts/watch.py) — board engine (`monitor.html` is its UI); [scripts/hosts.py](scripts/hosts.py) — host adapter.
- [references/monitor.md](references/monitor.md) — launch, report kinds, lifecycle. [references/host-facts.md](references/host-facts.md) — the cited per-host matrix behind `hosts.py`.
  [references/prior-art.md](references/prior-art.md) — prior fan-out skills, and the split this one is not.
