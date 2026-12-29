# fanout-build

Split one large task into N short-lived **worker sessions**, fold each worker's on-disk handoff
back into the main session, then clean the sessions up. The engine is first-class on Qoder
Desktop, where a worker is a real chat session driven through the built-in chat tools, and the
same loop runs on the Qoder CLI, Claude Code and Cursor as headless `qoder` / `claude` / `grok`
child processes, started, followed and stopped through `scripts/hosts.py`. Built for the work
that keeps running into the context limit: app builds, refactors, doc sets, datasets,
migrations, research audits, test suites.

The core invariant, on every host: **files are the transport, transcripts are not.** A worker
writes its deliverable into the project plus a 5-field handoff file; the main session reads a
1–3 KB digest per wave. Nothing is folded through chat text, so no host's chat window, context
limit or transcript format can lose part of a deliverable.

```
main session ──plan──▶ wave 0 ──dispatch──▶ worker T01 ──writes──▶ src/a.py + handoff
                                   ▶ worker T02 ──────────▶ src/b.py + handoff
                 ◀──fold── FOLD.md (per-task status, files, verify result, FOLLOWUPs)
```

What changes per host is only **how a child is started, followed, stopped and titled**. The
plan, the ownership check, the prompt, the handoff parse, the gate and the fold are the same
`fan.py` commands everywhere.

## Why this exists

The failure this replaces is not a slow agent. It is a capable agent that runs out of room
*mid-task* and loses work in three ways no prompt fixes:

1. **The context window becomes the container for the deliverable.** A big task folded into one
   session ends when the window cycles, and the summary that replaces it has already dropped bytes.
   `read_chat_session` hands back a bounded snapshot — 5 recent turns, 2,000 characters per item by
   default, tool outputs off unless asked ([references/api.md](references/api.md)) — and a CLI host
   has no read primitive to fold through at all. So the transport is files: the run pictured below
   turns 7 task entries and 6 worker handoffs into one 3,899-byte `FOLD.md`, 557 bytes per task
   against the 410 bytes each handoff averaged. One digest per wave, not one transcript per worker.
2. **Two workers on one file overwrite each other with no signal.** `plan` exits 1 on an overlap
   before anything is dispatched — `T01` and `T06` both claimed `src/store.py` in that run — so the
   split is refused at planning instead of being repaired after a merge.
3. **"DONE" is a claim, not a result.** `done` runs the task's own `--verify` command: `T07` shipped
   a 413-byte handoff, the gate exited 1, the close became `partial` and then `failed`. `fold`
   re-runs every gate at digest time, so a close that went stale reads `DRIFT` and leaves `FOLD.md`
   byte-identical rather than summarising a green run that never was.

The loop is `fan.py`, not a model call: 5 planned units, 3 dependency waves, `--max-parallel 3`,
zero model calls, and under a minute on the author's Windows box — 4.9 s on a GitHub ubuntu-latest
runner, re-measured by CI on every push. `docs/demo-stats.json` holds the run's own measurements and
`tools/check_repo.py` refuses a doc that has fallen behind them.

The mechanism is a folder of files rather than `/fork` — a fork inherits the history that filled the
window — rather than a hand-written tmux script, which has nothing to fold and nothing to gate, and
rather than one session editing 40 files, which has neither an ownership check nor a per-task gate.

It will not make a bad split good and it does not review a worker's code; below 3 units one session
is faster. `SKILL.md` says so and [Limits](#limits) keeps the honest list.

## How a run unfolds

Every picture below comes out of one real run of the loop on a test sample, not out of a mock-up.
`python tools/demo.py` drives the engine end to end against the `mock` host — 7 task entries (5
planned units in 3 waves), zero model calls, no network — and writes the run's own measurements into
`demo-meta.json`; `--stats docs/demo-stats.json` copies them into the committed
[docs/demo-stats.json](docs/demo-stats.json) that every byte count above is audited against (opt-in,
because a Linux runner measures different bytes and a CI job must not rewrite a doc artifact).
`python tools/make_docs_images.py` renders what that run left on disk:
`run.json`, `log.jsonl`, `FOLD.md` and four frames of the live board, with the four captions under
`board-run.png` built out of that metadata rather than typed. Re-run those two commands and every
number in the images moves with the run — and `tools/check_repo.py` fails if the README or a caption
is left behind.
The demo sets `FANOUT_ANON=1`, so the board prints `~` instead of a home directory and a published
frame cannot leak a username.

![One live board card: its eyes blink at 0 percent, the jar climbs to 35 when a child is launched, to 88 when the handoff lands, to 100 when the verify gate passes, then lifts under the pointer and sloshes on click](docs/fanout.gif)

That loop is one card filmed off a running board, not an animation. `python tools/make_docs_gif.py`
builds a throwaway run whose unit is a real `unittest` gate, serves the board with `watch.py up`,
starts headless Chrome on a throwaway profile and lets `scripts/gif.js` photograph the card through
six phases over the devtools protocol. The fills come from the engine: `hosts.py launch` starts the
child, `fan.py mark --status running` records it, the double's own handoff moves the card to 88, and
`fan.py done` runs the task's `--verify` gate and closes it. The only thing the capturer touches is
the card's transition *duration* — stretched so a 1 s fill can be sampled at screenshot cadence, then
removed again — and it fails the run if a phase shows no measurable motion, so a frozen card cannot
ship as a GIF. The double holds its handoff back for a dozen seconds (`--delay 12`, which sets
`FANOUT_MOCK_DELAY`), and that hold is what makes the 0 → 35 → 88 → 100 travel visible at all.

![The nine-step loop, the wave and ownership DAG, and the three refusals](docs/unfold.png)

Left is the procedure `SKILL.md` prescribes, with the command that actually ran. Middle is the DAG
that run's `plan` produced: three waves, `T06` parked before dispatch because two tasks claimed
`src/store.py`, `T07` added after planning and failed at its own gate. Right is the three refusals
that are the reason to run a loop instead of a prompt.

![The same run on the clock](docs/timeline.png)

Bars are worker lifetimes read off the run's own `sent` and `done` lines; peak concurrency measured
3 against `--max-parallel 3`. The red rule is the moment `fold` re-ran a gate that had been green at
close, found it red, and refused to write `FOLD.md`.

![Four frames of the live board: planned with the collision parked, three workers in flight on a 3-slot budget, the DRIFT refusal, the closed run](docs/board-run.png)

The three refusals, verbatim from that run's transcript (paths and the run id shortened):

```text
$ python -I scripts/fan.py plan                    # two tasks claim src/store.py
COLLISION: T01 owns src/store.py  T06 owns src/store.py
PLAN run=20261230-004028-demo tasks=6 waves=3 maxParallel=3
  rc=1  -> the split is refused, so nothing is dispatched over it

$ python -I scripts/fan.py done --task T07         # the worker reported DONE
TASK=T07 status=partial handoff=413B verify=fail
  rc=0  -> the handoff parsed, the --verify gate said otherwise: partial, not done

$ python -I scripts/fan.py fold                    # docs/index.md vanished after its close
DRIFT: 1 task(s) were green at close and are not green now:
  T05: verify pass->fail (was closed green) :: FileNotFoundError
FOLD REFUSED: fix or re-dispatch, then re-run fold with --allow-drift
  rc=1  -> FOLD.md byte-identical to the previous fold; the digest was not overwritten
```

## What you get

| Piece | What it does |
| --- | --- |
| `scripts/fan.py` | run state, dependency waves, ownership collision check, child prompts, handoff parsing, fold digest, archive batches — 20 subcommands (`init` … `selftest`, plus the `fail`/`block` shorthands), `selftest` built in |
| `scripts/hosts.py` | the host adapter: `detect` `verify` `build` `launch` `reap` `chase` `stop` `selftest` over `qoder` (mcp) · `qodercli` · `claude` · `cursor` · `mock` |
| `scripts/watch.py` | the board: one loopback server, a card + progress jar per worker, a live feed, the calls the orchestrator owes. `state` prints the same board as text with no server |
| `scripts/monitor.html` | the board's UI, served by `watch.py` |
| `scripts/jar.py` | ink sweep: every card text against every hue, fails under 4.5:1 |
| `scripts/snap.py` | PNG of the live board through headless Chrome, no browser panel needed |
| `references/` | the MCP tool contract, the host runbooks, the cited host matrix, worked splits per task kind, mid-run scaling, board reference |

## Requirements

**Any host** — Python 3.10+ on PATH as `python`, stdlib only, no third-party packages. Every
call is `python -I <script>`, which works from Git Bash, cmd and PowerShell on Windows and from
any POSIX shell on Linux. Node only for `scripts/motion.js` (an optional animation audit). The
engine and the adapter need no network at run time.

| Host | Needs | Notes |
| --- | --- | --- |
| Qoder Desktop | the built-in chat tools (`create_chat_session`, `wait_chat_sessions`, `read_chat_session`, `send_message_to_chat_session`, `respond_chat_session_interaction`, `stop_chat_session`, `rename_chat_session`) | the richest path: callbacks, titles, archiving. `hosts.py` prints the calls instead of making them — a Python process has no MCP connection |
| Qoder CLI | `qoder` on PATH | the only CLI host that was installed on the build box, so its flags are runtime-probed, not cited |
| Claude Code | `claude` on PATH | headless `-p` child per task. The desktop app reads the same `~/.claude/skills/` folder for local sessions but exposes no call-in API for follow-up or stop — `unverified` in [references/host-facts.md](references/host-facts.md), so it is not a fan-out host |
| Cursor | the terminal CLI binary — `grok` per the current docs, `agent` per the 2.4 changelog, `cursor-agent` legacy | `hosts.py` probes all three in that order and uses whichever exists. The **editor** (Agents Window) has no documented local programmatic dispatch — `unverified` — so the adapter drives the terminal surface |
| `Agent` subagents | nothing but the host you are already in | the fallback for a 1–2 unit wave, and it is the `SKILL.md` rule for small splits |

## Install

### Shortest path: the installer

`tools/install.sh` copies exactly the pieces a skill folder needs — `SKILL.md`, `references/`,
`scripts/` — into each host's folder, and never `plugin/`, `tools/`, a manifest or the repo root.
Run it from the repo root.

```bash
bash tools/install.sh                      # auto: every host folder that exists on this box
bash tools/install.sh --target claude      # one host; creates the folder when missing
bash tools/install.sh --target all --dry   # print the plan, write nothing
```

```powershell
powershell -NoProfile -File tools\install.ps1 -Target all -Dry   # same contract, Windows
```

It prints a `PERM host=… file=…` block with the scoped permission form the adapter passes a
headless child, and the path it would go at — it never edits a host config file, never uses sudo,
never touches the network. `INSTALL targets=N files=M dry=0` closes the run.

### Qoder (user-wide)

Qoder registers `~/.qoder/skills/<folder>/SKILL.md` and the folder name must equal the
frontmatter `name`, so copy the four pieces — not the whole repo. A `.claude-plugin/` inside
`~/.qoder/skills/` gets the folder registered twice under two ids. Project-level is
`.qoder/skills/<folder>/`.

```bash
gh repo clone suyogt9411/fanout-build ~/src/fanout-build   # or git clone the repo there
mkdir -p ~/.qoder/skills/fanout-build
cd ~/src/fanout-build && cp -r SKILL.md references scripts ~/.qoder/skills/fanout-build/
python -I ~/.qoder/skills/fanout-build/scripts/fan.py selftest    # SELFTEST pass=60 fail=0
```

Windows path: `%USERPROFILE%\.qoder\skills\fanout-build`. Restart the chat session; the skill
then appears in the catalog and routes on "split this into sessions". Which folder wins when the
same name exists at both levels is `unverified` — the vendor's two pages contradict each other, so
do not install a same-named skill at both.

### Claude Code

Personal `~/.claude/skills/fanout-build/SKILL.md`, project `.claude/skills/fanout-build/SKILL.md`
(also `<subdir>/.claude/skills/`, and a `--add-dir` directory). `grok` also reads
`~/.claude/skills/`, so that one folder covers Claude Code and part of Cursor.

```bash
claude plugin marketplace add suyogt9411/fanout-build
claude plugin install fanout-build@fanout-build
claude plugin validate .        # the authority on the manifests — run it before pushing
```

`npx skills add` and the directory walkers find the skill from the `SKILL.md` at the repo root;
the plugin path above is what `claude plugin marketplace add` reads. Deleting the skill folder is
the documented un-install and a live session picks it up.

### Cursor

The two surfaces read different roots, which is why the installer copies per target instead of
symlinking one: the editor reads `~/.cursor/skills/` and `~/.agents/skills/`, the terminal CLI
reads `~/.grok/skills/`, `~/.agents/skills/` and `./.grok/skills/` (walked up to the repo root)
and, for compatibility, `~/.claude/skills/` and `~/.codex/skills/`. `~/.agents/skills/` is the one
directory both surfaces read.

```bash
bash tools/install.sh --target cursor    # .cursor, .agents or .grok, whichever exists here
grok inspect                              # what the CLI actually discovers in this directory
```

`grok plugin …` / `grok plugin marketplace …` exist, but this repo ships no
`.cursor-plugin/marketplace.json`, so there is **no Cursor marketplace step** — Cursor loads the
skill folder.

### Any agent, by hand

```bash
npx skills add suyogt9411/fanout-build          # reads SKILL.md at the repo root
```

## Use

### Qoder Desktop

```bash
cd your-project
S=~/.qoder/skills/fanout-build/scripts
python -I $S/fan.py init --name app --kind code --max-parallel 4
python -I $S/watch.py up                      # board URL, opened in the in-app browser
# fill .fanout/latest/brief.md, then:
python -I $S/fan.py task --id T01 --title "offline pytest suite" --owns tests/ --spec-file specs/t01.md --accept "pytest -q green" --verify "pytest -q"
python -I $S/fan.py plan                      # waves; refuses overlapping ownership and cycles
python -I $S/fan.py next                      # ready tasks inside the budget
python -I $S/fan.py dispatch --task T01       # prints the child prompt + create_chat_session args
python -I $S/fan.py sent --task T01 --session <sessionId>
python -I $S/fan.py done --task T01           # parses the handoff, runs the task's --verify gate
python -I $S/fan.py fold --wave 0 --done-only # re-verifies every close, writes FOLD.md
python -I $S/fan.py archive-args && python -I $S/fan.py doctor
```

### Claude Code / Cursor / Qoder CLI

`hosts.py` stands in for the three MCP call sites. Run from the project root; `--root` is then
optional because both engines walk up to find `.fanout`. `SKILL_DIR` below is the install folder
from the section above, for the host you are on.

```bash
python -I "$SKILL_DIR/scripts/hosts.py" detect                  # HOST <name> bin=<path|absent> … ready=yes|no
python -I "$SKILL_DIR/scripts/hosts.py" verify --host claude     # FLAG lines, then VERIFY host=claude pass=N fail=M (exit 2 = binary absent)
python -I "$SKILL_DIR/scripts/hosts.py" build  --task T01 --host claude
#   PROMPT=<path> · ARGV=… · COMMAND=… · PROMPT-TRANSPORT=stdin ; flags the --help probe did not see are dropped
python -I "$SKILL_DIR/scripts/hosts.py" launch --task T01 --host claude
#   LAUNCH T01 pid=N host=claude kind=cli log=logs/T01.out.jsonl ; records sent --session "claude:<pid>"
python -I "$SKILL_DIR/scripts/hosts.py" reap   --task T01        # TASK=T01 state=running|finished|dead-unclean host_session=… exit=…
python -I "$SKILL_DIR/scripts/hosts.py" chase  --task T01 --text "the handoff has no VERIFY line"
python -I "$SKILL_DIR/scripts/hosts.py" stop   --task T01        # SIGINT → SIGTERM → forced kill; FINAL reap-state=…
python -I "$SKILL_DIR/scripts/fan.py"   done --task T01 && python -I "$SKILL_DIR/scripts/fan.py" fold --wave 0 --done-only
```

Where a CLI child's output lands, all under `.fanout/<run>/`: the prompt it was fed
(`prompts/<id>.txt`), its result JSON and stderr (`logs/<id>.out.jsonl`, `logs/<id>.err.txt`),
the pid and exit stamp (`pids/`), the handoff (`handoff/<id>.md`), the `host`/`pid`/
`hostSession`/`exit`/`log` keys `hosts.py` adds to `run.json`, and the cached flag verdict
(`hosts-verify.json`). Nothing goes anywhere else.

Exit codes are stable because CI greps them: **0** the thing happened · **1** an assertion or
verification failed (also an unknown `--host`) · **2** the host binary is absent · **3** no
`.fanout` run or no such task. `--host auto` walks `qoder, qodercli, claude, cursor, mock` and
takes the first ready one; `qoder` counts as ready only with `FANOUT_QODER_MCP=1`, and a binary that
is not on `PATH` is pointed at with `FANOUT_BIN_<HOST>=<path>`.

Full procedure: [SKILL.md](SKILL.md). Per-host commands, stop semantics and the cost lines:
[references/hosts.md](references/hosts.md). Every folder, binary and flag with its citation:
[references/host-facts.md](references/host-facts.md).

## What it runs, sends, and fetches

- Runs `python -I` on the scripts in this repo. `fan.py` executes each task's `--verify`
  gate in your project — a command you wrote on the `task` line, never anything fetched from
  the network. `--accept` is different: it is prose copied into the worker's brief as the
  acceptance rule, and nothing runs it.
- `hosts.py` starts your **host binary** and nothing else: `detect` and `verify` only run
  `<bin> --help`, `build` writes a prompt file, `launch` spawns one detached child of that
  binary with the prompt on stdin. On a CLI host that child talks to *your own* Claude / Cursor /
  Qoder account or key, under your existing login — the adapter sends the child prompt to the
  local binary and nothing else. No telemetry, no update check, no extra network egress from
  `hosts.py`, and no third-party API of any kind.
- Writes only inside `.fanout/` in your project (`run.json`, `tasks/`, `handoff/`, `prompts/`,
  `logs/`, `pids/`, `mock/`, `hosts-verify.json`, `monitor.jsonl`, `log.jsonl`, `FOLD.md`) and
  the deliverables your workers produce. A child inherits the project as its working directory,
  so it writes the same files you would.
- `watch.py` binds `127.0.0.1` only, read-only, one server per run via a pidfile. Nothing is
  uploaded, nothing is fetched at runtime.
- Qoder Desktop session calls go to your own Qoder account through the built-in chat tools. Each
  worker is a full conversation, so parallelism costs quota — the skill starts at 4 and says to
  raise it only to the number of units that are actually ready. On a CLI host the cost is your
  Claude/Cursor subscription or key; `reap` echoes the child's own `total_cost_usd` as `cost=…`
  where the host reports it.
- Permanent deletion of archived Qoder sessions stays a human action in Settings; the agent route
  is not available. The skill prints the batches and stops there.

## Checks

```bash
python -I scripts/fan.py selftest       # 60 assertions over the engine
python -I scripts/hosts.py selftest     # 359 assertions over the adapter, on the mock host — no vendor binary needed
python -I scripts/watch.py check        # 66 assertions: docs vs code, no invented surface
python -I scripts/jar.py                # contrast sweep, AA on every hue
bash tools/install.sh --target claude --dry   # PLAN lines + NOTE dry-run-wrote-nothing
python tools/check_repo.py              # spec frontmatter, links, plugin copy, local-path leaks, README images
python tools/demo.py --no-shots        # the run behind docs/*.png: 7 entries, 0 model calls
python tools/demo.py --stats docs/demo-stats.json   # only to refresh the committed measurements
python tools/make_docs_images.py        # redraws docs/ from out/demo and prints the four derived captions
python tools/make_docs_gif.py           # films docs/fanout.gif off a live board (needs Chrome + node)
bash tools/host_probe.sh                # PROBE verdict=pass hosts=mock — the collaborator host report, on the double
bash tools/publish.sh --dry-run         # the five repo gates: fan, watch, jar, plugin drift, check_repo
```

`bash tools/publish.sh` additionally turns the directory into a git repo with a first commit and
prints the two steps it will not do for you: create the GitHub repository, and push.

All of the above run in CI on every push and PR, across Python 3.10/3.12/3.13, including an
end-to-end `--host mock` loop (init → task → plan → launch → reap → done → fold), `tools/demo.py
--no-shots` (the run the pictures above came from, with all three refusals asserted), and the
installer dry run; CI installs no host binary and needs no browser.

CI runs on `ubuntu-latest` while the engine was written on Windows, which is the point of it: the
first public run failed three assertions that were green locally, and they turned out to be POSIX
defects — `/proc` keeps an entry for an unreaped zombie so `stop` escalated signals at a dead
process, and `launch --dry` only kept its "wrote nothing" contract where the host binary happened to
be installed. Both are fixed and now asserted on every platform (`FANOUT_BIN_<HOST>` points the
adapter at a path that does not exist to force the absent-host leg). `watch.py check` is the one that keeps the docs honest: it
fails if `SKILL.md` or `references/monitor.md` claims an op, a report kind, a route, a percent
floor or a DOM hook the code does not have.

## Layout

```
SKILL.md                  the skill (root, so `npx skills add` finds it)
README.md                 the human-facing tour, including the pictures from a real run
docs/                     unfold.svg/png · timeline.svg/png · board-run.png · fanout.gif · demo-stats.json
                            — generated by tools/, committed, and gated against the README by tools/check_repo.py
references/               api.md · kinds.md · grow.md · monitor.md · hosts.md · host-facts.md · prior-art.md
                          host-checklist.md — what each adapter leg should print on your box
scripts/                  fan.py · hosts.py · watch.py · monitor.html · jar.py · snap.py · motion.js · gif.js
plugin/                   Claude Code + Codex plugin: manifests + a copy of the skill
.claude-plugin/           marketplace.json, what `claude plugin marketplace add` reads
tools/install.sh          installer for qoder / claude / cursor skill folders (bash)
tools/install.ps1         the same contract on Windows PowerShell
tools/demo.py             deterministic mock-host run + board screenshots -> out/demo/ (--stats commits it)
tools/make_docs_images.py draws docs/unfold.svg, docs/timeline.svg and docs/board-run.png from out/demo/
tools/make_docs_gif.py    films one live card through six phases -> docs/fanout.gif (needs Chrome + node)
tools/host_probe.sh       the one-command host report a collaborator runs on a box with claude or cursor
tools/check_repo.py       repo gate (frontmatter, links, sync, leaks, adapter surface, CI wiring, doc-vs-adapter flags)
tools/prior_art_matrix.py offline concept counts against the prior-art docs
tools/sync_plugin.py      refreshes plugin/skills/ from the root; --check is the drift gate
.github/workflows/        checks.yml
.github/ISSUE_TEMPLATE/   host-report.yml · bug-report.yml · config.yml — the intake for those reports
CONTRIBUTING.md           how to run a probe, what to file, and the seven checks a PR has to pass
AGENTS.md                 operating manual for agents working in this repo
```

`plugin/skills/fanout-build/` is a generated copy. Edit the root, then
`python tools/sync_plugin.py` — CI fails on drift.

## Limits

- Re-verify at fold costs one gate run per closed task per wave.
- The staleness fingerprint is `path:mtime:size`, not content: a same-size rewrite inside the
  same second can slip it.
- Children inherit the parent's model; `model` needs an exact `modelKey` and fails rather than
  falling back.
- Forks inherit history — the opposite of the point here; use fresh sessions.
- The board is per run and loopback-only; `log.jsonl` stays the ground truth.
- **A headless CLI child cannot answer a permission prompt.** It is launched with a pre-granted
  scoped set (`--permission-mode accept_edits --allowed-tools …` on `qodercli`,
  `--permission-mode acceptEdits --permission-prompts none --allowedTools …` on `claude`, where
  `none` makes it *deny* instead of hanging an orphan). A child that still hits a wall writes
  `BLOCKED:` in its handoff and stops; the blanket form (`--dangerously-skip-permissions`,
  `--always-approve`) is opt-in per launch via `--force`, never a default.
- **No `supervise` callbacks on a CLI host.** Follow a run with `hosts.py reap`, once per
  supervising turn — a sleep loop burns the context the fan-out was supposed to save. `reap` is
  idempotent and re-reads the tree, and it writes the board lines itself.
- **No session archive or restore primitives on a CLI host.** The transcript is already a local
  file under `.fanout/<run>/logs/`, plus each CLI's own store; permanent delete is your file
  manager or the vendor's own command (`claude plugin uninstall …`, `grok sessions delete <id>`).
- **Two of the five hosts have never been probed on the author's box.** `detect` here prints
  `qoder=no qodercli=yes claude=no cursor=no mock=yes`, so the `claude` and `cursor` flag lines are
  documentary until a runtime `--help` probe sees them — which is what `hosts.py verify` is for, and
  what the adapter refuses to guess without. The CLI legs themselves are proven by
  `hosts.py selftest`'s mock host (plumbing, not task completion) and by `tools/demo.py` end to end.
  `grok` has no published signal contract, so `stop` reads the verdict back off disk instead of
  trusting a signal, and it is documented but not wired into `ORDER`. The mock host's spec `kind` is
  `test` (a `hosts.py` field, not a `fan.py --kind` value), so a mock run is a double: never fold a
  mock wave into a delivery.
  **If you have either binary, one command turns that paragraph into a data point:**
  [Test it on your box](#test-it-on-your-box-help-wanted).

## Test it on your box (help wanted)

The adapter is runtime-probed on purpose — a `claude` or `cursor-agent` installed on your machine
knows things the author's machine has never seen, and the flag table should reflect yours, not a
doc page. Two hosts are waiting on exactly that. Nothing is uploaded: the probe prints a block, you
paste it into an issue.

```bash
bash tools/host_probe.sh                 # mock: the full loop, no vendor binary, no login, no cost
bash tools/host_probe.sh claude          # detect + verify + build --dry — starts nothing
bash tools/host_probe.sh cursor --live   # one real child, chased --dry, stopped at the end
bash tools/host_probe.sh all             # everything detect reports ready=yes
```

| host | what is proven | what your run adds |
| --- | --- | --- |
| `qoder` (Desktop) | the whole loop, in this app | — |
| `qodercli` | detect · verify · build · launch · reap · chase · stop | — |
| `mock` | 359 adapter assertions + a 7-unit run, in CI on 3.10/3.12/3.13 | — |
| `claude` | vendor-cited flag table, never probed | `verify` output: which flags your version still advertises |
| `cursor` | vendor-cited flag table, never probed | `verify` + one `--live` launch: the approval flag is `unverified` until a probe sees it |
| `grok` | documented, not in `ORDER` | a second data point before anyone adds it |

**[Report a host run](https://github.com/suyogt9411/fanout-build/issues/new?template=host-report.yml)**
— the form wants host, version, OS, Python, the legs that ran, and the transcript. A red leg is the
most useful report there is: it means the table claims something your binary dropped.
[references/host-checklist.md](references/host-checklist.md) is the runbook — what each line should
say, what each failure means, and the PowerShell commands if you would rather not use bash.
Bugs, docs gaps and a host we do not list at all go in the same tracker; see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Related work

Parallel agent dispatch is a populated niche — merge bots, dispatch-governance skills, pane
launchers, 200-agent audits. [references/prior-art.md](references/prior-art.md) is the cited ledger
(12 projects, captured 2026-12-30), what each one gates, and the six things none of them carries
together, reproduced offline with `python tools/prior_art_matrix.py --doc label=path`. This skill is
**not** a merge tool and **not** a worktree manager: it hands each worker disjoint ownership so there
is nothing to merge.

## License

MIT — see [LICENSE](LICENSE).
