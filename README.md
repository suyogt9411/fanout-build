# fanout-build

![Illustration: one orchestrating card fans six worker cards out and folds them back into a single digest](docs/banner.png)

**Give your agent more room by using less of yours.** `fanout-build` splits one large task into
short-lived **worker sessions**, keeps their output in files, and folds the results back into your main
session as one small digest — before the context window fills and starts quietly forgetting.

An Agent Skill for Qoder Desktop, Qoder CLI, Claude Code and Cursor. On Qoder a worker is a real chat
session; on a CLI host it is a headless child process. Same commands, same gates, same fold. Built for
the work that keeps running into the limit: app builds, refactors, doc sets, datasets, migrations,
research audits, test suites.

## Three commands

```bash
bash tools/install.sh --target claude      # or qoder · cursor · all   (--dry prints the plan)
cd your-project
python -I ~/.claude/skills/fanout-build/scripts/fan.py init --name app --kind code --max-parallel 4
```

Then tell the agent **"split this into sessions"**. It plans dependency waves, refuses overlapping file
ownership, launches the workers, follows them, and hands you `FOLD.md`. The procedure is
[SKILL.md](SKILL.md); a run explained step by step is
[references/walkthrough.md](references/walkthrough.md).

Python 3.10+ on PATH as `python`, stdlib only, no third-party packages, no network at run time.

## What a run looks like

![One live board card: its eyes blink at 0 percent, the jar climbs to 35 when a child is launched, to 88 when the handoff lands, to 100 when the verify gate passes, then lifts under the pointer and sloshes on click](docs/fanout.gif)

That is one card filmed off a running board, not an animation. `tools/make_docs_gif.py` drives it
through `hosts.py launch`, `fan.py mark --status running` and `fan.py done`, and `scripts/gif.js`
fails the capture if any phase shows no measurable motion — a frozen card cannot ship as a GIF.

## Why this exists

The failure is not a slow agent. It is a capable one that runs out of room *mid-task*, and no prompt
fixes what happens next:

| What goes wrong in one big session | What the loop does instead |
| --- | --- |
| A cycled context window is replaced by a summary that has already dropped bytes — `read_chat_session` returns a **bounded snapshot** (5 turns, 2,000 characters per item, tool output off unless asked) | deliverables move as **files**: the run's 7 task entries and 6 worker handoffs fold into one 3,899-byte `FOLD.md`, 557 bytes per task |
| Two workers on one file overwrite each other with no signal | `plan` refuses the overlap before dispatch: `T06` parked, because `T01` already owns `src/store.py` |
| A worker's "DONE" is a claim | `done` runs the task's own `--verify` gate: `T07` shipped a 413-byte handoff — the run averaged 410 bytes each handoff — and still closed `partial`, then `failed` |

Measured on the run in the pictures below: 5 planned units in 3 dependency waves on a
`--max-parallel 3` budget, zero model calls, under a minute on the author's Windows box —
4.9 s on a GitHub ubuntu-latest runner, re-measured by CI on every push. The run's own measurements are
[docs/demo-stats.json](docs/demo-stats.json), the read-window contract is
[references/api.md](references/api.md), and the long version — including how each published number is
audited — is [references/why.md](references/why.md).

## How a run unfolds

![The nine-step loop, the wave and ownership DAG, and the three refusals](docs/unfold.png)

![The same run on the clock: worker lifetimes, peak concurrency, and the moment fold refused](docs/timeline.png)

![Four frames of the live board: planned with the collision parked, three workers in flight on a 3-slot budget, the DRIFT refusal, the closed run](docs/board-run.png)

Left is the procedure with the command that actually ran, middle is the DAG `plan` produced, right is
the three refusals that make a loop worth running. Bars are worker lifetimes read off the run's own
`sent` and `done` lines; the red rule is `fold` re-running a gate that had gone stale. The caption
under each board frame is derived from that run's metadata, never typed. Full read-out, with the
refusals verbatim: [references/walkthrough.md](references/walkthrough.md).

The three refusals, verbatim from that run's transcript:

```text
$ python -I scripts/fan.py plan            COLLISION: T01 owns src/store.py  T06 owns src/store.py   rc=1
$ python -I scripts/fan.py done --task T07 TASK=T07 status=partial handoff=413B verify=fail          rc=0
$ python -I scripts/fan.py fold            DRIFT: T05: verify pass->fail · FOLD REFUSED              rc=1
```

## What you get

| Piece | What it does |
| --- | --- |
| [`scripts/fan.py`](scripts/fan.py) | run state, dependency waves, ownership check, child prompts, handoff parsing, fold digest, archive batches — 20 subcommands, `selftest` built in |
| [`scripts/hosts.py`](scripts/hosts.py) | the host adapter: `detect` `verify` `build` `launch` `reap` `chase` `stop` over `qoder` · `qodercli` · `claude` · `cursor` · `mock` |
| [`scripts/watch.py`](scripts/watch.py) | the board: one loopback server, a card + progress jar per worker, a live feed. `state` prints the same board as text, no server |
| [`scripts/monitor.html`](scripts/monitor.html) | the board's UI, served by `watch.py` |
| [`scripts/jar.py`](scripts/jar.py) · [`scripts/snap.py`](scripts/snap.py) · [`scripts/gif.js`](scripts/gif.js) | contrast sweep (AA on every hue), PNG capture of the live board, the docs loop |
| [`references/`](references/) | the MCP contract, per-host runbooks, the cited host matrix, split rules per task kind, mid-run scaling, the board reference |

## Install

`tools/install.sh` (and `tools/install.ps1`, same contract) copies exactly what a skill folder needs —
`SKILL.md`, `references/`, `scripts/` — into each host's folder, and never `plugin/`, `tools/` or a
manifest. It prints the scoped permission form the adapter passes a headless child, and never edits a
host config, uses sudo, or touches the network.

```bash
bash tools/install.sh                    # every host folder that exists on this box
bash tools/install.sh --target qoder --dry   # one host, print the plan, write nothing
powershell -NoProfile -File tools\install.ps1 -Target all -Dry
```

| Host | Folder | Notes |
| --- | --- | --- |
| Qoder Desktop | `~/.qoder/skills/fanout-build/` | the richest path: real chat sessions, callbacks, titles, archiving. Windows: `%USERPROFILE%\.qoder\skills\` |
| Claude Code | `~/.claude/skills/` · `.claude/skills/` | also `claude plugin marketplace add suyogt9411/fanout-build` |
| Cursor | `~/.agents/skills/` (both surfaces read it) | `bash tools/install.sh --target cursor`, then `grok inspect` to see what it found |
| Any agent | `npx skills add suyogt9411/fanout-build` | reads the `SKILL.md` at the repo root |

Which folders each host actually reads, with citations:
[references/host-facts.md](references/host-facts.md). Why the editor and the terminal CLI need
different roots: [references/hosts.md](references/hosts.md).

## Use

```bash
python -I $S/fan.py init --name app --kind code --max-parallel 4   # $S = the install folder's scripts/
python -I $S/watch.py up          # the board, on 127.0.0.1 only
python -I $S/fan.py brief --file brief.md
python -I $S/fan.py task --id T01 --title "offline pytest suite" --owns tests/ \
    --accept "pytest -q green" --verify "pytest -q"                # accept is prose, verify runs
python -I $S/fan.py plan          # waves; refuses overlap and cycles
python -I $S/fan.py next          # ready tasks inside the budget
python -I $S/fan.py dispatch --task T01                            # prompt + the host call to make
python -I $S/fan.py done --task T01                                # parse the handoff, run the gate
python -I $S/fan.py fold --wave 0 --done-only                      # re-verify everything, write FOLD.md
python -I $S/fan.py doctor && python -I $S/fan.py archive-args
```

On a CLI host, `hosts.py launch / reap / chase / stop` stands in for the three MCP call sites —
[references/walkthrough.md](references/walkthrough.md) has both transcripts. `--accept` is prose copied
into the worker's brief; `--verify` is the command the engine executes at close and again at fold.

## What it runs, sends and fetches

- Runs `python -I` on this repo's scripts, plus each task's `--verify` command — one you wrote on the
  `task` line, never anything fetched from the network.
- `hosts.py` starts **your host binary** and nothing else; that child talks to *your own* Claude /
  Cursor / Qoder account under your existing login. No telemetry, no update check, no third-party API,
  nothing uploaded, nothing fetched at run time.
- Writes only inside `.fanout/` in your project, plus what your workers produce. `watch.py` binds
  `127.0.0.1`, read-only, one server per run.
- Parallelism costs quota: each Qoder worker is a full conversation, so the skill starts at 4 and
  raises only to the units actually ready. Permanent deletion of archived sessions stays a human action
  in Settings — the skill prints the batches and stops there.

## Checks

Everything below runs offline, needs no agent binary and no browser, and runs in CI on Python
3.10/3.12/3.13:

```bash
python -I scripts/fan.py selftest        # SELFTEST pass=60 fail=0   the engine
python -I scripts/hosts.py selftest      # SELFTEST pass=359 fail=0  the adapter, on the mock host
python -I scripts/watch.py check         # CHECK   pass=66  fail=0   docs vs code, no invented surface
python -I scripts/jar.py                 # JAR     fail=0            contrast AA on every hue
python tools/check_repo.py               # REPO    pass=403 fail=0   links, leaks, plugin copy, README numbers, front-page shape
python tools/demo.py --no-shots          # the run the pictures came from: 7 entries, 0 model calls
bash tools/host_probe.sh                 # PROBE   verdict=pass      the collaborator host report
bash tools/publish.sh --dry-run          # the five repo gates
```

CI runs on `ubuntu-latest` while the engine was written on Windows, which is the point of it: the first
public run failed three assertions that were green locally, and they were real POSIX defects.
`tools/make_docs_images.py` redraws `docs/` from the run; only
`tools/demo.py --stats docs/demo-stats.json` refreshes the committed measurements.

## Layout

```
SKILL.md                  the skill (at the root, so `npx skills add` finds it)
README.md                 this tour
docs/                     banner · social-preview · unfold · timeline · board-run · fanout.gif · demo-stats.json
                            generated by tools/, committed, gated against the README by tools/check_repo.py
references/               api.md · why.md · walkthrough.md · kinds.md · grow.md · monitor.md · hosts.md
                            · host-facts.md · prior-art.md · host-checklist.md
scripts/                  fan.py · hosts.py · watch.py · monitor.html · jar.py · snap.py · motion.js · gif.js
plugin/                   Claude Code + Codex packaging: manifests + a generated copy of the skill
tools/                    install.sh · install.ps1 · demo.py · make_docs_images.py · make_docs_gif.py
                            host_probe.sh · check_repo.py · sync_plugin.py · publish.sh · prior_art_matrix.py
.github/                  checks.yml + the issue forms the host reports land in
CONTRIBUTING.md           how to run a probe, what to file, the seven checks a PR has to pass
AGENTS.md                 operating manual for agents working in this repo
```

`plugin/skills/fanout-build/` is generated. Edit the root, then `python tools/sync_plugin.py`.

## Limits

- Re-verifying at fold costs one gate run per closed task per wave.
- The staleness fingerprint is `path:mtime:size`, not content: a same-size rewrite inside the same
  second can slip it.
- Children inherit the parent's model; `model` needs an exact `modelKey` and fails rather than falling
  back. Forks inherit history — the opposite of the point — so use fresh sessions. The board is per run
  and loopback-only; `log.jsonl` stays the ground truth.
- **A headless CLI child cannot answer a permission prompt.** It launches with a pre-granted scoped
  set; a child that still hits a wall writes `BLOCKED:` in its handoff and stops. The blanket form
  (`--dangerously-skip-permissions`, `--always-approve`) is opt-in per launch via `--force`, never a
  default.
- **No `supervise` callbacks on a CLI host.** Follow a run with `hosts.py reap`, once per supervising
  turn — a sleep loop burns the context the fan-out was supposed to save.
- **No session archive or restore on a CLI host.** The transcript is already a local file under
  `.fanout/<run>/logs/`; permanent delete is your file manager or the vendor's own command.
- **Two of the five hosts have never been probed on the author's box.** `detect` here prints
  `qoder=no qodercli=yes claude=no cursor=no mock=yes`, so the `claude` and `cursor` flag lines stay
  documentary until a `--help` probe on a real install sees them. The plumbing is proven; the flag
  table is what your machine adds — see below.

## Test it on your box (help wanted)

The adapter is runtime-probed on purpose: a `claude` or `cursor-agent` on your machine knows things the
author's has never seen, and the flag table should reflect yours. Nothing is uploaded — the probe
prints a block, you paste it into an issue.

```bash
bash tools/host_probe.sh                 # mock: the full loop, no vendor binary, no login, no cost
bash tools/host_probe.sh claude          # detect + verify + build --dry — starts nothing
bash tools/host_probe.sh cursor --live   # one real child, chased --dry, stopped at the end
```

| Host | Proven | What your run adds |
| --- | --- | --- |
| `qoder` (Desktop) | the whole loop, in this app | — |
| `qodercli` | all seven legs | — |
| `mock` | 359 adapter assertions + a 7-unit run, in CI on 3.10/3.12/3.13 | — |
| `claude` · `cursor` | vendor-cited flag table, never probed | which flags *your* version still advertises |
| `grok` | documented, not in `ORDER` | a second data point before anyone adds it |

**[Report a host run](https://github.com/suyogt9411/fanout-build/issues/new?template=host-report.yml)**
— the form wants host, version, OS, Python, the legs that ran, the transcript. A red leg is the most
useful report there is: it means the table claims something your binary dropped. The runbook — what
each line should say and what each failure means, with PowerShell equivalents — is
[references/host-checklist.md](references/host-checklist.md). Bugs, gaps and unlisted hosts go in the
same tracker; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Related work

Parallel agent dispatch is a populated niche — merge bots, dispatch-governance skills, pane launchers.
[references/prior-art.md](references/prior-art.md) is the cited ledger (12 projects) and the six things
none of them carries together, reproducible offline with `python tools/prior_art_matrix.py --selftest`.
This is **not** a merge tool and **not** a worktree manager: workers get disjoint ownership, so there is
nothing to merge.

## License

MIT — see [LICENSE](LICENSE).
