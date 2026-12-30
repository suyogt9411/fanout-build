# Contributing

Two kinds of contribution move this repo the most, and neither requires writing code.

## 1. Run a host probe (fastest, highest value)

The host adapter builds each child's command line from a flag table it verifies by running
`<bin> --help` on the machine that will use it. Two hosts — `claude` and `cursor` — have never been
probed on the author's box, so their flag lines are documentary. Your machine can turn that into a
measurement in about a minute:

```bash
git clone https://github.com/suyogt9411/fanout-build.git && cd fanout-build
bash tools/host_probe.sh claude          # or cursor, or all — starts nothing, launches nothing
```

Paste the block into **[report a host run](https://github.com/suyogt9411/fanout-build/issues/new?template=host-report.yml)**.
`--live` adds one real child (your login, your quota) if you want the launch/reap/chase/stop legs
too. What each line should print, and what each failure means:
[references/host-checklist.md](references/host-checklist.md).

A red leg is the better report. `FLAG --max-turns MISSING` means the table claims something your
version dropped, and that is a doc-and-code fix with your transcript as the citation.

## 2. Use it on a real task and file what broke

The loop is the product: `init → brief → split → plan → dispatch → supervise → close → fold → archive`.
Anything that made you fight the machinery is a bug — a worker that narrated instead of writing a
handoff, a `COLLISION` you thought was wrong, a `DRIFT` you could not clear, a percent that lied.
Include the last ~20 lines of `.fanout/<run>/log.jsonl` (it is the ground truth) and redact paths.

## Making a change

Read [AGENTS.md](AGENTS.md) first; it is the operating manual for this repo and it explains the
invariants the gates enforce. The short version:

- **Edit the root, never `plugin/skills/fanout-build/`.** Then `python tools/sync_plugin.py` — CI
  fails on drift.
- **Docs may not claim what the code lacks.** `watch.py check` audits the board surface,
  `tools/check_repo.py` audits the adapter surface: any `hosts.py <sub>` or flag inside a code span
  must exist in `scripts/hosts.py`, and every vendor flag in a `claude`/`grok`/`cursor-agent` span
  must be one the adapter knows. Adding a subcommand, a host or an exit code means updating
  `HOST_CMDS` in `tools/check_repo.py`, `references/hosts.md`, `references/host-checklist.md` and
  this README in the same commit.
- **Never invent a flag.** A flag needs a citation in `references/host-facts.md` *and* a passing
  runtime probe; what has neither stays marked `unverified`.
- **`scripts/monitor.html` is executable code.** One nested quote in its inline script broke the
  board in every browser while every text check still passed, so `watch.py check` runs
  `node --check` on it. Same for `scripts/gif.js`.
- **`docs/*.png` and `docs/fanout.gif` are generated.** `python tools/demo.py --stats
  docs/demo-stats.json && python tools/make_docs_images.py` redraws the stills and the committed
  measurements from the test-sample run;
  `python tools/make_docs_gif.py` redraws the loop from a live board. Never hand-edit them.
- **A README number is a measurement, not prose.** `docs/demo-stats.json` holds what
  `tools/demo.py` measured on the published run — the engine's own `PLAN` / `COLLISION` / `done` /
  `DRIFT` lines plus the byte lengths of the files it wrote — and `tools/check_repo.py` fails when the
  `## Why this exists` figures, the four `board-run.png` captions or the run metadata stop agreeing.
  Refresh the docs and the sentences that quote them move in the same commit, or the gate says so.
  The file is written only when `--stats` names it: `FOLD.md` embeds paths and a Linux runner measured
  3,696 bytes against the 3,899 here, so an incidental CI run must not overwrite the artifact the docs
  are audited against. Counts are gated exactly, byte figures and wall clock inside a ±20% band; CI
  re-runs the demo, asserts the run's *shape* (units, waves, statuses, the collision and drift ids)
  did not move, and separately proves its own run stayed under 60 seconds.
- **Budgets:** `SKILL.md` body ≤16 KB, frontmatter `description` ≤1024 chars. Long prose goes to
  `references/`, which is read on demand.
- **Bump `version`** in `plugin/.claude-plugin/plugin.json` and `plugin/.codex-plugin/plugin.json` on
  any user-visible change — CI fails if the two disagree or stop being `x.y.z` — or installed copies
  stop updating. `.claude-plugin/marketplace.json` is the catalogue entry and carries no version.

Before opening a PR:

```bash
python -I scripts/fan.py selftest        # SELFTEST pass=60  fail=0
python -I scripts/hosts.py selftest      # SELFTEST pass=359 fail=0
python -I scripts/watch.py check         # CHECK   pass=66  fail=0
python -I scripts/jar.py                 # JAR     fail=0
bash tools/host_probe.sh                 # PROBE   verdict=pass, on the mock host
python tools/check_repo.py               # REPO    pass=403 fail=0
python tools/sync_plugin.py --check      # SYNC    drift=0
```

All seven run in CI on Python 3.10/3.12/3.13 without a host binary, a browser or a model call;
`tools/check_repo.py` shells out to `sync_plugin.py --check` itself, so the plugin mirror cannot rot
without a green pipeline noticing.
CI runs on Linux while the engine was written on Windows, and that has already caught two real POSIX
defects — so a failure you cannot reproduce locally is worth reporting with your `uname -a`.

## Scope

This skill is a fan-out loop: sessions are temporary, deliverables move as files, and the board is
the interface. It is **not** a merge tool and **not** a worktree manager — workers get disjoint
ownership so there is nothing to merge. Proposals that push it toward either are more likely to be
declined than argued with. Nested fan-out, forking a worker, and a per-child model override without
an exact `modelKey` are out by design, with the reasons in [AGENTS.md](AGENTS.md).

MIT, same as the repo. Paste-ready output and honest transcripts are the currency here.
