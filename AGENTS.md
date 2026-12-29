# AGENTS.md

Operating manual for agents working **in this repository** (as opposed to running the skill on a
task, which is `SKILL.md`'s job).

## What this repository is

One Agent Skill: `fanout-build`. `SKILL.md` is the decision procedure; `references/` holds the
material loaded on demand — the MCP contract (`api.md`), the per-host runbook (`hosts.md`), the
cited host matrix (`host-facts.md`), the board (`monitor.md`), split rules (`kinds.md`, `grow.md`)
and the cited prior-art ledger (`prior-art.md`);
`scripts/` is the engine (`fan.py`), the host adapter (`hosts.py`), the monitor board (`watch.py` +
`monitor.html`) and its audits (`jar.py` contrast, `motion.js` animation, `snap.py` capture).
`tools/` holds the repo gate and plugin sync, the two installers (`install.sh`, `install.ps1`), the
prior-art matrix, and the pair that produces the README pictures (`demo.py` runs the loop on a test
sample, `make_docs_images.py` draws `docs/` from what it wrote).
`plugin/` is the Claude Code / Codex packaging of the same skill, generated from the root.

## Editing rules

1. **Edit the root, never `plugin/skills/fanout-build/`.** Then `python tools/sync_plugin.py`.
   CI fails on drift.
2. **Docs may not claim what the code lacks.** `watch.py check` reads `SKILL.md` and
   `references/monitor.md` and fails on an undocumented op, a `--kind` outside `KINDS`, a percent
   that is not the code's `FLOOR`, a route the handler never serves, or a `waitFor`/`#id` hook the
   board stopped rendering. If you add or remove a board surface, touch the docs and the check
   together. `tools/check_repo.py` does the same job for the adapter: any `hosts.py <sub>` or
   flag inside a code span or fenced block must exist in `scripts/hosts.py`, and every vendor flag
   in a `claude`/`grok`/`agent`/`cursor-agent`/`qoder` span must be one the adapter knows.
3. **No machine-local paths, no personal names, no links using the `file` scheme.** Everything is
   either relative (`references/api.md`) or written as `$SKILL_DIR/scripts/fan.py`, which
   `SKILL.md` defines. `tools/check_repo.py` enforces it, across `.md/.py/.json/.yml/.sh/.ps1`, and
   fails on an installer reference that is not repo-root-relative.
4. **Budgets:** `SKILL.md` body ≤16 KB, frontmatter `description` ≤1024 chars (420 by convention —
   it is injected into every turn of every session that has the skill registered). Long prose goes
   to `references/`, which is read on demand.
5. **Frontmatter fields only:** `name`, `description`, and optionally `license`, `allowed-tools`,
   `metadata`, `version`. `name` must equal the install folder name.
6. Bump `version` in both `plugin/.claude-plugin/plugin.json` and
   `plugin/.codex-plugin/plugin.json` on any user-visible change, or installed copies stop updating.
7. **`scripts/hosts.py` is the only file allowed to talk to a non-Qoder host.** The engine is
   host-blind on purpose: `fan.py` knows runs, waves, ownership, prompts, handoffs and folds, and
   nothing else. A change that needs `fan.py` to learn a binary name, a CLI flag or a host's
   session store is the wrong shape — put it in the adapter, and keep `run.json`'s host keys
   (`host`, `pid`, `hostSession`, `exit`, `log`) additive so an unknown host can never confuse
   `status`, `session`, `digest` or `owns`.
8. **A doc may not claim a flag runs when it does not.** `--accept` is prose copied into the
   worker's brief; `--verify` is the command `fan.py` executes at `done` and again at `fold`. Those
   two are different words and the docs must keep them different — `tools/demo.py` asserts the
   executed gate (`want="verify=fail"`), so a doc that swaps them fails the run.
9. **`scripts/monitor.html` is executable code, not markup.** One nested quote in an inline
   `<script>` broke the board in every browser and every text-level doc check still passed, so
   `watch.py check` now extracts the script and runs `node --check` on it. If you touch the board's
   JS, run `python -I scripts/watch.py check` before anything else.
10. **`docs/*.png` are generated, so they are regenerable — never hand-edit them.**
    `python tools/demo.py && python tools/make_docs_images.py` redraws `unfold.svg/png`,
    `timeline.svg/png` and `board-run.png` out of `out/demo/`, and the generator exits
    `DOCS FAIL` on an SVG that is not well-formed XML. The demo sets `FANOUT_ANON=1` so the board
    prints `~` instead of a home path; `out/` is gitignored precisely because a real run's JSON does
    contain one. `tools/check_repo.py` fails if a README image is missing, tiny, hotlinked, or has no
    alt text, or if that anon line is removed.
11. **Never invent a flag in the adapter or in a doc.** `hosts.py`'s flag table is runtime-probed:
   `verify` runs `<bin> --help` and caches the verdict in `.fanout/<run>/hosts-verify.json`,
   `build` drops any flag the probe did not see, and `launch` refuses without
   `--allow-unverified`. So do not "fix" a doc line by hardcoding a guessed flag — a flag needs a
   citation in `references/host-facts.md` *and* a passing probe, and what has neither stays marked
   `unverified`. Exit codes are part of the contract, because CI greps them: **0** the thing
   happened · **1** an assertion or verification failed (also an unknown `--host`) · **2** the host
   binary is absent · **3** no `.fanout` run or no such task. Adding a subcommand, a host or an
   exit code means updating `HOST_CMDS` in `tools/check_repo.py`, `references/hosts.md` and the
   README in the same commit.

## Checks before committing

```bash
python -I scripts/fan.py selftest     # expect SELFTEST pass=N fail=0
python -I scripts/hosts.py selftest   # expect SELFTEST pass=N fail=0 — the mock host, no vendor binary
python -I scripts/watch.py check      # expect CHECK pass=N fail=0
python -I scripts/jar.py              # expect JAR fail=0
bash tools/install.sh --dry --target claude   # expect PLAN + INSTALL … dry=1 + NOTE dry-run-wrote-nothing
python tools/sync_plugin.py           # refresh the plugin copy after any root edit
python tools/check_repo.py            # expect REPO pass=N fail=0
python tools/prior_art_matrix.py --selftest   # expect MATRIXSELFTEST pass=14 fail=0
python tools/demo.py --keep          # the loop end to end on a test sample -> out/demo/
python tools/make_docs_images.py     # redraws docs/ from that run
```

`fan.py selftest`, `hosts.py selftest` and `watch.py check` build throwaway runs under a temp dir
and clean up; they need no Qoder session, no agent binary, no network and no browser. `hosts.py
detect` is read-only and reports `ready=no` for a host with no binary — that is the correct
answer, not a failure. `snap.py` and `motion.js` need a real Chrome on `--remote-debugging-port`
and are not part of CI.

## Design invariants (do not break silently)

- Deliverables move between sessions as **files**, never as chat text. On Qoder,
  `read_chat_session` is a bounded window and anything folded through it loses bytes; on a CLI host
  there is no read primitive to fold through at all — the child's own output is already files
  (`logs/<id>.out.jsonl`, `handoff/<id>.md`). See [references/hosts.md](references/hosts.md).
- The host adapter changes **how a child starts, is followed, is stopped and what it is called** —
  never how a deliverable moves. `done`, `fold`, `doctor` and the handoff format must stay
  identical on every host, and a new host must work without touching `fan.py`.
- `done` is the only 100%. An in-flight worker never exceeds 97%, and `emit` is display-only —
  a card may go stale, it may never go green on a claim the code did not verify.
- A close is stored with a `path:mtime:size` fingerprint and **re-verified at fold**; a task that
  was green at close and is red at fold is `DRIFT` and blocks `FOLD.md`.
- The board is loopback-only, read-only, one server per run (`monitor.json` pidfile), and the only
  UI a run gets. `log.jsonl` stays the ground truth.
- Session lifecycle on Qoder uses the built-in chat tools, and the `qoder` host prints those calls
  rather than making them — a Python process has no MCP connection. Permanent delete stays a
  human action in Settings; the code must not pretend otherwise. A CLI host has no session store
  to drive, which is why its legs are `launch` / `reap` / `chase` / `stop`.

## Things that are intentionally not supported

Forking a worker (inherits history, which defeats the point), a nested fan-out (workers may not
create sessions), a per-child model override without an exact `modelKey`, and any fallback to
another device when a peer is offline. Also: relaying a permission prompt from a headless CLI child
to the orchestrator — a child that hits one is denied (or stops) and writes `BLOCKED:` in its
handoff, because nothing is there to answer it; and archiving a CLI host's transcript through the
skill — there is no archive call site on those hosts, so cleanup is the vendor's own command or
your file manager.
