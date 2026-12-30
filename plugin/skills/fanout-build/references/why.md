# Why the loop exists (the case study the README compresses)

The README sells `fanout-build` in a screenful. This is the long version: the failure it replaces,
what the run actually measured, and how each published number gets audited.

## The failure is not a slow agent

It is a capable agent that runs out of room *mid-task* and loses work in three ways no prompt fixes.

**1. The context window becomes the container for the deliverable.** A big task folded into one
session ends when the window cycles, and the summary that replaces it has already dropped bytes.
`read_chat_session` hands back a bounded snapshot — 5 recent turns, 2,000 characters per item by
default, tool outputs off unless asked ([api.md](api.md)) — and a CLI host has no read primitive to
fold through at all. So the transport is files: the run in the README turns 7 task entries and 6
worker handoffs into one 3,899-byte `FOLD.md`, 557 bytes per task against the 410 bytes each handoff
averaged. One digest per wave, not one transcript per worker.

**2. Two workers on one file overwrite each other with no signal.** `plan` exits 1 on an overlap
before anything is dispatched — `T01` and `T06` both claimed `src/store.py` in that run — so the
split is refused at planning instead of being repaired after a merge.

**3. "DONE" is a claim, not a result.** `done` runs the task's own `--verify` command: `T07` shipped
a 413-byte handoff, the gate exited 1, the close became `partial` and then `failed`. `fold` re-runs
every gate at digest time, so a close that went stale reads `DRIFT` and leaves `FOLD.md`
byte-identical rather than summarising a green run that never was.

## Why this shape and not the obvious alternatives

- **not `/fork`** — a fork inherits the history that filled the window, which is the whole problem.
- **not a hand-written tmux script** — it has nothing to fold and nothing to gate.
- **not one session editing 40 files** — no ownership check, no per-task gate, no digest.
- **not a merge tool or a worktree manager** — workers get disjoint ownership, so there is nothing to
  merge. [prior-art.md](prior-art.md) is the cited ledger of the 12 projects that do the adjacent
  thing, and what none of them carries together.

It will not make a bad split good and it does not review a worker's code. Below 3 units, one session
is faster — `SKILL.md` says so, and the README's Limits keeps the honest list.

## Where every published number comes from

The README's figures and the four captions under `docs/board-run.png` are one fact travelling through
four files, and `tools/check_repo.py` asserts each hop:

```
fan.py / hosts.py stdout ──▶ tools/demo.py ──▶ out/demo/demo-meta.json
  (PLAN · COLLISION · done · DRIFT lines,        (the run's own measurements,
   plus os.path.getsize on the files it wrote)    gitignored)
                                   │
                                   ├──▶ docs/demo-stats.json   (committed, --stats only)
                                   │           │
                                   │           ├──▶ tools/make_docs_images.py:board_captions(meta)
                                   │           │      → the four captions printed on docs/board-run.png
                                   │           │
                                   │           └──▶ tools/check_repo.py: README == demo-stats.json
                                   │
                                   └──▶ tools/check_repo.py: the captions are derived, and no
                                            hand-typed caption string survives in the generator
```

`tools/demo.py` parses the engine's own lines with named groups and takes the byte lengths of the
files the engine wrote. If the engine stops printing a line a caption quotes, the demo exits nonzero
(`DEMO FAIL the engine never printed what the captions cite: …`) rather than publishing a blank
number. That is how a published caption once survived a fixture change and said "5 units" over a
7-entry run: the numbers were typed.

### What is exact and what is a band

| Claim | Gate | Why |
| --- | --- | --- |
| units, tasks, waves, `maxParallel`, statuses, handoff count, the collision and drift ids | exact | same fixture, same engine, any OS |
| `FOLD.md` 3,899 B · 557 B/task · 410/413 B handoffs · `log.jsonl` | ±20% | `FOLD.md` embeds paths, so a Linux runner measured 3,696 B and 381/384 B there |
| wall clock | bound, not equality | the same `--no-shots` run measured 35.2 s then 18.6 s on one box: the mock double's children are process-bound. CI asserts its own `0 < secs < 60` and prints `DEMOBOUND` |
| the 97% in-flight ceiling in caption 2 | parsed | `ceiling_pct()` reads the literal out of `scripts/watch.py`'s ramp expression instead of repeating it |

CI re-runs the demo on `ubuntu-latest` across Python 3.10/3.12/3.13, prints `DEMO_SHAPE compared=13
drift=none` against the committed metadata, and installs no host binary and no browser. The committed
`docs/demo-stats.json` is refreshed only deliberately —
`python tools/demo.py --stats docs/demo-stats.json` — because an incidental CI run must not rewrite
the artifact the docs are audited against.
