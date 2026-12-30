# AGENTS.md

Operating manual for agents working **in this repository** (as opposed to running the skill on a
task, which is `SKILL.md`'s job).

## What this repository is

One Agent Skill: `fanout-build`. `SKILL.md` is the decision procedure; `references/` holds the
material loaded on demand — the MCP contract (`api.md`), the per-host runbook (`hosts.md`), the
cited host matrix (`host-facts.md`), the board (`monitor.md`), split rules (`kinds.md`, `grow.md`)
and the cited prior-art ledger (`prior-art.md`), the case study the README compresses (`why.md`), the
run behind the pictures (`walkthrough.md`), plus the runbook a collaborator follows to probe a host
this box has never seen (`host-checklist.md`);
`scripts/` is the engine (`fan.py`), the host adapter (`hosts.py`), the monitor board (`watch.py` +
`monitor.html`) and its audits (`jar.py` contrast, `motion.js` animation, `snap.py` capture,
`gif.js` the docs loop).
`tools/` holds the repo gate and plugin sync, the two installers (`install.sh`, `install.ps1`), the
prior-art matrix, the pair that produces the README stills (`demo.py` runs the loop on a test
sample and measures it, `--stats docs/demo-stats.json` commits those numbers, and
`make_docs_images.py` draws `docs/` from what that run wrote, captions included), `make_docs_gif.py`
which films `docs/fanout.gif` off a live board, and `host_probe.sh`, the one-command host
report the README and `CONTRIBUTING.md` ask outsiders to run.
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
   JS, run `python -I scripts/watch.py check` before anything else. `scripts/gif.js` is the same kind
   of file and gets the same `node --check`, from `tools/check_repo.py`.
10. **`docs/*.png` and `docs/fanout.gif` are generated, so they are regenerable — never hand-edit
    them.**
    `python tools/demo.py --stats docs/demo-stats.json && python tools/make_docs_images.py` redraws
    `unfold.svg/png`, `timeline.svg/png` and `board-run.png` out of `out/demo/`, and the generator
    exits `DOCS FAIL` on an SVG that is not well-formed XML. The demo sets `FANOUT_ANON=1` so the board
    prints `~` instead of a home path; `out/` is gitignored precisely because a real run's JSON does
    contain one. `tools/check_repo.py` fails if a README image is missing, tiny, hotlinked, or has no
    alt text, or if that anon line is removed. The GIF comes from `python tools/make_docs_gif.py`,
    which drives the fills with `hosts.py launch`, `fan.py mark --status running` and `fan.py done`
    so every percent in a frame is a state the engine wrote; `scripts/gif.js` fails the run when a
    phase shows no measurable motion, when a fill's duration was not actually stretched, or when the
    card outgrows the crop — measured on the *tallest* frame, because a running card grows a `said`
    row and its dots row can wrap, and 15 clipped frames is exactly the defect this gate now catches.
    The double holds its handoff back on `FANOUT_MOCK_DELAY` (what `tools/make_docs_gif.py --delay`
    sets, and it holds once, on a launch turn only) because an unheld double ships inside a second and
    the running state never reaches film. `--stitch-only` re-cuts the loop from kept frames with no
    browser, which is how the palette was chosen: 256 colours with error diffusion turned off is
    387 KB where 64 colours with Floyd–Steinberg was 1466 KB, because dithering makes every frame
    differ from the last and defeats the diff optimiser.
11. **Never invent a flag in the adapter or in a doc.** `hosts.py`'s flag table is runtime-probed:
   `verify` runs `<bin> --help` and caches the verdict in `.fanout/<run>/hosts-verify.json`,
   `build` drops any flag the probe did not see, and `launch` refuses without
   `--allow-unverified`. So do not "fix" a doc line by hardcoding a guessed flag — a flag needs a
   citation in `references/host-facts.md` *and* a passing probe, and what has neither stays marked
   `unverified`. Exit codes are part of the contract, because CI greps them: **0** the thing
   happened · **1** an assertion or verification failed (also an unknown `--host`) · **2** the host
   binary is absent · **3** no `.fanout` run or no such task. Adding a subcommand, a host or an
   exit code means updating `HOST_CMDS` in `tools/check_repo.py`, `references/hosts.md`,
   `references/host-checklist.md`, the legs in `tools/host_probe.sh` and the README in the same
   commit — the gate checks that the runbook names every host in `ORDER` and that every leg the
   probe script runs is a real subcommand.
12. **A README number is a run measurement, or it does not go in.** The four captions under
   `docs/board-run.png` are built by `tools/make_docs_images.py:board_captions(meta)` out of the run
   metadata, and every figure in the README's `## Why this exists` section is cross-checked against
   `docs/demo-stats.json` by `tools/check_repo.py`. That file is committed because `out/` is
   gitignored, and `tools/demo.py` writes it **only** when `--stats` names it: the run measures itself
   from the engine's own `PLAN` / `COLLISION` / `done` / `DRIFT` stdout and the byte lengths of the
   files it produced, and it exits nonzero the moment the engine stops printing one of them — but a
   byte figure is one box's measurement (a Linux runner got 3,696 B of `FOLD.md` against 3,899 B here,
   4.9 s against 35 s), so an incidental CI run must not overwrite the artifact the docs are audited
   against. Counts are gated exactly, bytes and wall clock within ±20%, and CI compares the run's shape
   across platforms. So a new claim means a new measurement beside it: typing `5 units` over a 7-entry
   run is the defect this rule exists because it caught.

13. **The README is a front page, not a paper, and `tools/check_repo.py` keeps it one.** Shape gates:
    ≤260 lines, ≤2,600 words, a picture above the first code fence, a fence inside the first 40 lines,
    ≥4 embedded frames, `## Three commands` before `## Why this exists`, no heading carrying an ungated
    number, and exactly three command lines in the lead block — measured against a census of
    fifteen popular agent/dev-tool READMEs (codex 519 words, vite 442, paru 463, playwright 1453), all
    of them under this cap. The case study lives in `references/why.md` and `references/walkthrough.md`,
    and the gates hold both ends: each must exist, be linked from the README, and keep the audit-chain
    tokens (`demo-meta.json`, `board_captions(meta)`, `3,696`, `±20%`, `DEMO_SHAPE`) and the verbatim
    refusals. So prose that leaves the README has to land somewhere gated, not vanish. `docs/banner.png`
    is the one `docs/` image no script draws: it stays between 20 KB and 900 KB, its alt text says
    `Illustration` so nobody reads art as a screenshot, and `docs/banner-prompt.md` keeps the generator,
    the board's own hexes from `scripts/monitor.html` and the resize recipe. Regenerate art with the
    image tool, never by hand-editing pixels, and never put a screenshot there — the four real frames are
    `docs/board-run.png`.
    The lead heading is `## Three commands`, not `## Sixty seconds`. The old name was honest (install 1.2 s
    + init 0.25 s, three reps into a scratch `HOME`, measured 2026-12-30) but it was the one figure on the
    front page with nothing gating it, and a wall-clock heading covers a human pasting while the reader's
    actual cost is the agent's first turn. A heading names a countable fact or it names nothing: the gate
    fails on any digit or time word in an H2, so a future edit either keeps the promise provable or moves
    the number into `## Why this exists`, where `DEMOBOUND` and the ±20% bands already back it.
    Every one of those gates was mutation-tested before it was trusted: refilling the README with a long
    section, gutting the three-command block, dropping two frames, moving the argument above the start,
    relabelling the art as a screenshot, stubbing `docs/banner.png` to 1 KB, deleting an audit token from
    `references/why.md`, quoting a stale gate count, restoring the `## Sixty seconds` heading, growing the
    lead block to four commands, pasting a live commit sha into an issue form's sample output — 22 mutations, each caught by a named FAIL and each restored afterwards,
    so a green run means the gate can see the damage it claims to prevent. The harness lives in `out/`
    (gitignored, like every measurement) and its stale-count case reads the number out of the README
    instead of hardcoding it, so it cannot rot into an assertion about a string that no longer exists.
    The band is 33 `ok()` call sites — 27 for the front page and the two reference docs, 5 for the
    link-share card, 1 on the issue-form sample — and the gate's own count moved 323 -> 403 with it, because the per-link and
    per-published-file loops iterate over the new docs and the links that reach them. `REPO pass=N` in the
    README and `CONTRIBUTING.md` is that count, and it is a gate now, so the number in the docs is
    measured at the commit that prints it — a claim of "+N gates" belongs in a commit message only beside
    both counts, never as a guess.
    `docs/social-preview.png` is the 1200x630 card GitHub renders when the repo URL is pasted somewhere, a
    centre crop of the banner rather than a second render so the two cannot drift. GitHub has no REST route
    for it (GET/POST/PUT/PATCH on `/repos/{owner}/{repo}/social_preview` all answer 404 with `admin: true`,
    verified 2026-12-30; the string is absent from `docs.github.com/en/rest/repos/repos.md`), so the file
    ships and a human uploads it from **Settings -> General -> Social preview**. A gate on the artifact is
    the part an API call could never have given: a green run means the card still exists, is still the
    right shape, still fits the 1 MB cap, and is still derived from the committed banner.
    The same reasoning retired the last history-dependent claim on the page: `.github/ISSUE_TEMPLATE/
    host-report.yml` used to paste `repo_sha=b675f63` into its sample output, which is a pointer into
    mutable history — that commit's own message still says three earlier commits "read as unlinked on the
    profile", which stopped being true when GitHub re-anchored the numeric noreply form to the renamed
    account (all 12 commits on `main` now resolve to `suyogt9411`, checked through the API on 2026-12-30).
    Rewriting the message to drop the paragraph would change 9 of 12 SHAs, leave the tree byte-identical
    and change nothing a reader sees, so it stays. A gate now rejects any `repo_sha=<hex>` in a form
    placeholder, so the sample can never again point at a commit a rewrite could orphan.

## Checks before committing

```bash
python -I scripts/fan.py selftest     # expect SELFTEST pass=N fail=0
python -I scripts/hosts.py selftest   # expect SELFTEST pass=N fail=0 — the mock host, no vendor binary
python -I scripts/watch.py check      # expect CHECK pass=N fail=0
python -I scripts/jar.py              # expect JAR fail=0
bash tools/host_probe.sh              # expect PROBE verdict=pass hosts=mock live=0 anon=1
bash tools/install.sh --dry --target claude   # expect PLAN + INSTALL … dry=1 + NOTE dry-run-wrote-nothing
python tools/sync_plugin.py           # refresh the plugin copy after any root edit
python tools/check_repo.py            # expect REPO pass=N fail=0
python tools/prior_art_matrix.py --selftest   # expect MATRIXSELFTEST pass=14 fail=0
python tools/demo.py --keep          # the loop end to end on a test sample -> out/demo/
python tools/make_docs_images.py     # redraws docs/ from that run, captions derived from its metadata
python tools/make_docs_gif.py        # refilms docs/fanout.gif off a live board (Chrome + node)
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
