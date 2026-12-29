# Prior art — what already exists, and what this is not

Ledger captured **2026-12-30** through the GitHub search API plus `ghkit.py fetch` (star counts,
language and `pushed=` are the search row at that date, so they drift). Read it before filing an
issue that says "this is a clone of X", and before writing the repo's About box. Citation shape is
`owner/repo:path:lines@blob-sha`.

## Name collisions checked

| Query | Result |
| --- | --- |
| `fanout-build in:name` | 2 substring hits (`nat-build-with-oracle/codex-fanout`, `lza0829/buildcache-02-module-local-or-fanout`), **no repo named `fanout-build`** |
| `fanout` as a name | taken: the **`fanout` org** (Fanout.io — `pushpin` 3,895★, `django-eventstream` 871★), `byJoey/fanout` 415★, `sunfmin/fanout` 390★, `Breadstick-Crumbs/fanout` 6★ |
| `fanout-skill` | `khtsn/fanout-skill` (0★, JavaScript, no description), `phenomenoner/baton-fanout-skill` 1★ |
| code search `fanout-build` | file paths, not repos: `blueif16/PiFlow:.claude/skills/piflow-init/references/blueprints/spec-fanout-build.md@5e812bb09862`, `hardimpactdev/orbit:dev/fanout/fanout-build.sh@7d8e3fd918d2` |

`fanout-build` is therefore free as a repository name; `fanout` alone is not discoverable.

## The adjacent projects

| Repo | ★ / lang / pushed | Unit of parallelism | How a deliverable moves | What it decides or gates | Hosts | What it has that this skill does not |
| --- | --- | --- | --- | --- | --- | --- |
| `Breadstick-Crumbs/fanout` | 6 / JS / 2026-12-12 | one **git worktree + branch** per agent | commits on branches | merges every branch, runs your tests, routes a failure back to the agent that caused it — README.md:21-31@24da2dd684e3 | Claude Code, Codex | a real **merge-integration** solver and a published benchmark ("0 merge conflicts, 0 repair commits"); Node 18+/git 2.38+ |
| `phenomenoner/baton-fanout-skill` | 1 / — / 2026-08 | subagent or worktree | not its problem | a **governance** decision: whether delegating earns its coordination cost, then the smallest reliable shape — SKILL.md:14-22@ab367aeb2e4f | Claude-style skills | a formal dispatch/decline policy; it is an adaptation of `cablate/baton` pinned `77f12e600406` under MIT with a `NOTICE.md` |
| `RZfive/fangyang-le` | 12 / Shell / 2026-12-14 | one window per agent, driven through `herdr` | the agents' own windows | which control environment to run the `herdr`/`hc` commands from — SKILL.md:6-32@da9c8f4580e1 | "Claude Code, OpenCode, Codex, Gemini & 20+" | the widest host matrix, and an `install.sh` that copies to a stable dir before symlinking |
| `legtar/claude-session-fanout` | 0 / PowerShell / 2026-08 | **existing** sessions in Windows Terminal panes, 3 per tab | none — it is a launcher | nothing; UIA + Win32 keyboard input, "not for a headless server" — README.md:1-20@d2cfa3c8b13c | Claude Code, OpenCode | a polished *human* cockpit for watching many panes |
| `lachiejames/fan-out-audit` | 8 / — / 2026-04 | up to 200 Claude Code agents | findings into one audit | breadth for a single read-only job | Claude Code | 200-way scale on one repo |
| `aarondfrancis/counselors` | 670 / TS / 2026-02 | one prompt → many agents | chat answers | comparing the answers | "multiple AI coding agents" | a product UI for asking N agents the same question |
| `UditAkhourii/adhd` | 4,743 / TS / 2026-12 | tree-of-thought branches | tool results | prune, then keep the surviving branch | Claude + Codex Agent SDK | search-with-pruning as the core algorithm, and 4.7k stars of attention |
| `duolahypercho/gauntlet-loop` | 186 / Shell / 2026-07 | fan-out builders | artifacts | a harsh separate critic + blind A/B judging | Claude Code, Codex | the critic/judge role split |
| `TaewoooPark/scholar-megasearch` | 32 / Python / 2026-08 | subagents across 20+ scholarly sources | citations | source coverage | Claude Code | a domain-tuned corpus instead of a general task |
| `rssprivacy-commits/handoff-fanout` | 3 / Python / 2026-07 | coding sessions | a "5-layer" auto-handoff | handoff freshness | Claude Code, Cursor, Aider | the closest *transport* idea, no wave/ownership/gate model |
| `superpowers:dispatching-parallel-agents` | a skill in the same catalog as this one | 2+ independent tasks | the subagent's report | when to split | whatever the host exposes | guidance only — no run state, no engine, no verification |
| `khtsn/fanout-skill` | 0 / JS / 2026-12-03 | undocumented | undocumented | undocumented | undocumented | nothing measurable — empty description, 0★ |

## Verified capability matrix

Not adjectives — mention counts, produced offline by `python tools/prior_art_matrix.py --doc label=path`
against the pinned docs below (each project's primary doc; this repo's row is its whole doc+script set,
so read the right-hand numbers as "the concept is load-bearing here", not as a ratio).

| doc | brief | owns | waves | handoff | fingerprint | re-verify | fold | board | hosts | exit-codes | installer | packaging | gates | lifecycle |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `Breadstick-Crumbs/fanout` README.md@24da2dd684e3 | 2 | 38 | 7 | 0 | 0 | 0 | 0 | 0 | 104 | 1 | 5 | 5 | 1 | 7 |
| `phenomenoner/baton-fanout-skill` SKILL.md@ab367aeb2e4f | 8 | 16 | 4 | 0 | 0 | 0 | 0 | 0 | 6 | 0 | 0 | 0 | 0 | 6 |
| `RZfive/fangyang-le` SKILL.md@da9c8f4580e1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 11 | 0 | 3 | 0 | 0 | 0 |
| `rssprivacy-commits/handoff-fanout` README.md@9b5440684fa1 | 0 | 3 | 2 | 26 | 0 | 0 | 0 | 1 | 2 | 0 | 2 | 0 | 0 | 0 |
| `lachiejames/fan-out-audit` README.md@91f9b0875634 | 1 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 9 | 0 | 0 | 0 | 0 | 0 |
| `legtar/claude-session-fanout` README.md@d2cfa3c8b13c | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0 | 0 | 0 |
| `superpowers:dispatching-parallel-agents` SKILL.md (6.3.0) | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| **this repo** (SKILL.md, README, AGENTS, 4 references, fan.py, hosts.py, watch.py, check_repo.py, install.sh) | 79 | 76 | 69 | 155 | 36 | 68 | 146 | 159 | 781 | 28 | 119 | 36 | 62 | 158 |

Three concepts are **zero in all seven competitor docs and dense here**: `fingerprint` (36),
`re-verify`/drift (68), `fold`/digest (146). Two more are near-zero: a live `board` (1 mention, in
`handoff-fanout`, for something else) and a documented `exit-code` contract (1, in Breadstick).

Method limits, stated because they cut both ways: this counts *vocabulary in the primary doc*, not
source. `Breadstick-Crumbs/fanout` genuinely does verify — after merging every branch, in a different
word-set — so its zeros mean "not a per-task close/re-fold gate", not "no tests". `RZfive/fangyang-le`
and `legtar` may implement more than they document. Nobody's source tree was cloned and audited for
this table; `--selftest` proves only that the counters fire.

## What this skill is: the six things none of the rows above carries together

1. **The unit is a real conversation with a lifecycle, not a process.** On Qoder a worker is a chat
   session the orchestrator can create, wait on, read, message, answer a permission prompt for,
   rename, stop and archive — the call sites are in [api.md](api.md). No row above touches Qoder.
2. **Files are the transport and the shape is checked.** Six fields (`STATUS SUMMARY FILES VERIFY
   NOTES ANSWER`, [fan.py:49](../scripts/fan.py)) parsed out of `handoff/<id>.md`, never out of a
   transcript. `handoff-fanout` has an auto-handoff; nothing else has a schema.
3. **Ownership is enforced before dispatch.** `plan` refuses overlapping `--owns` sets and reports
   dependency cycles ([fan.py:482](../scripts/fan.py), `cmd_plan` at 515) — the collision category
   `fanout` (Breadstick) solves *after* the fact, at merge time.
4. **A green close can go red and the fold notices.** `path:mtime:size` fingerprint
   ([fan.py:682](../scripts/fan.py)) plus re-verify at fold, and `DRIFT` blocks `FOLD.md` from being
   written at all ([fan.py:804](../scripts/fan.py), and `fan.py selftest` asserts exactly that at
   [fan.py:1124](../scripts/fan.py)).
5. **The host layer is an adapter with a contract.** One frozen surface — `detect verify build launch
   reap chase stop selftest` over `qoder, qodercli, claude, cursor, mock`
   ([hosts.py:74](../scripts/hosts.py)), flags proven by a runtime `<bin> --help` probe, absent
   binary → exit 2, stable exit codes CI greps. `fangyang-le` covers more hosts; it does not claim
   them only after probing them.
6. **It ships as a skill, not a CLI.** Frontmatter contract, Claude Code + Codex plugin manifests,
   two installers, and 123 repo gates in [../tools/check_repo.py](../tools/check_repo.py) that fail
   when a doc names a subcommand, flag or `--kind` the code lacks.

## What this skill deliberately is not

- **Not a merge tool.** It gives each worker disjoint file ownership so there is nothing to merge;
  it does not reconcile N branches, run a merge bot, or preview conflicts. If your split has two
  workers touching one file, that is `Breadstick-Crumbs/fanout`'s problem, and the right fix here is
  a better split (`kinds.md`).
- **Not a decision policy about whether to fan out.** `baton-fanout-skill` is that skill and does it
  well; this one assumes you already decided and gives you the machinery, plus a `--max-parallel 4`
  starting budget and the quota note in [hosts.md](hosts.md).
- **Not a pane manager.** `legtar/claude-session-fanout` is; this skill's board is one loopback
  server bound to `127.0.0.1` ([watch.py:442](../scripts/watch.py)), read-only, per run.
- **Not a scale demo.** 200 agents on one read-only audit is `fan-out-audit`. This is bounded by
  ready-ness and quota, by design: `next` only hands out tasks whose deps are folded.

## Positioning that survives contact with the above

Lead with the failure mode this fixes — *the work outgrows one context window* — and with the two
words nobody else uses: **fold** and **DRIFT**. Say Qoder-first and Claude/Cursor-CLI-second in the
About box; the session lifecycle is the part no competitor can copy without a chat-session API.
Do not claim "first fan-out skill"; the table above is 12 rows deep and several are older and 4,700×
more starred. The claim that holds is: *files-not-transcripts fan-out with per-task ownership, a
re-verified fold, a live board, and a probed five-host adapter, packaged as a publishable skill.*

## License note

Nothing from any row above is copied into this repo — no code, no prose, no directory layout. This
file is citation. Before borrowing wording from any of them, read its `LICENSE` first
(`python <ghkit> get <owner>/<repo> LICENSE`) and follow `baton-fanout-skill`'s pattern: pin the
upstream blob SHA and ship a `NOTICE.md`.
