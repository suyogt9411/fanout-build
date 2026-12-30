# Walkthrough: the run behind the pictures

Every image on the README came out of one deterministic run — `python tools/demo.py` — against the
`mock` host: no agent binary, no model call, no network, no quota. This is what each frame shows, the
refusals verbatim, and how the loop is driven on each host. The numbers' provenance is in
[why.md](why.md); the per-host contract is in [hosts.md](hosts.md).

## The nine steps, the DAG, the three refusals

`docs/unfold.png` is three panels from that one run:

| Panel | Source | What it proves |
| --- | --- | --- |
| left | the `transcript.txt` the run wrote | the procedure [../SKILL.md](../SKILL.md) prescribes, with the command that actually ran |
| middle | `run.json` | the DAG `plan` produced: three waves, `T06` parked before dispatch, `T07` added after planning and failed at its own gate |
| right | exit codes | the three refusals — overlap, red gate, drift — which are the reason to run a loop instead of a prompt |

`docs/timeline.png` plots the same run on the clock. Bars are worker lifetimes read off the run's own
`sent` and `done` lines; peak concurrency measured 3 against `--max-parallel 3`. The red rule is the
moment `fold` re-ran a gate that had been green at close, found it red, and refused to write `FOLD.md`.

## The refusals, verbatim

Paths and the run id shortened; these are the engine's own lines, and `tools/demo.py` asserts on each
of them (`want="COLLISION"`, `want="verify=fail"`, `want="DRIFT"`):

```text
$ python -I scripts/fan.py plan                    # two tasks claim src/store.py
COLLISION: T01 owns src/store.py  T06 owns src/store.py
PLAN run=…-demo tasks=6 waves=3 maxParallel=3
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

The refusal is not undone by fixing the tree: the close that lied is re-taken (`done --task T05`) and
only then folded. A demo run fails if any of those lines stops appearing, because the board captions
quote them.

## `docs/board-run.png`

Four frames of the live board, photographed by `scripts/snap.py` through headless Chrome at the four
moments that matter — planned with the collision parked, three workers in flight, the DRIFT refusal,
the closed run. The caption under each tile is built by
`tools/make_docs_images.py:board_captions(meta)` out of the run metadata, so a frame and its caption
cannot drift apart. `FANOUT_ANON=1` is set before the run starts, so the board prints `~` instead of a
home directory and a published frame cannot leak a username; `tools/check_repo.py` fails if that line
is removed.

## `docs/fanout.gif`

One card filmed off a running board, not an animation. `tools/make_docs_gif.py` builds a throwaway run
whose unit is a real `unittest` gate, serves the board with `watch.py up`, starts headless Chrome on a
throwaway profile and lets [../scripts/gif.js](../scripts/gif.js) photograph the card through six
phases over the devtools protocol. The fills come from the engine: `hosts.py launch` starts the child,
`fan.py mark --status running` records it, the double's own handoff moves the card to 88, and `fan.py
done` runs the task's `--verify` gate and closes it. The only thing the capturer touches is the card's
transition *duration* — stretched so a 1 s fill can be sampled at screenshot cadence, then removed —
and it fails the run if a phase shows no measurable motion, so a frozen card cannot ship as a GIF. The
double holds its handoff back for a dozen seconds (`--delay 12`, which sets `FANOUT_MOCK_DELAY`), and
that hold is what makes the 0 → 35 → 88 → 100 travel visible at all.

## Driving the loop on each host

Qoder Desktop, where a worker is a real chat session:

```bash
cd your-project
S=~/.qoder/skills/fanout-build/scripts
python -I $S/fan.py init --name app --kind code --max-parallel 4
python -I $S/watch.py up                      # board URL, opened in the in-app browser
# fill .fanout/latest/brief.md, then:
python -I $S/fan.py task --id T01 --title "offline pytest suite" --owns tests/ \
    --spec-file specs/t01.md --accept "pytest -q green" --verify "pytest -q"
python -I $S/fan.py plan                      # waves; refuses overlapping ownership and cycles
python -I $S/fan.py next                      # ready tasks inside the budget
python -I $S/fan.py dispatch --task T01       # prints the child prompt + create_chat_session args
python -I $S/fan.py sent --task T01 --session <sessionId>
python -I $S/fan.py done --task T01           # parses the handoff, runs the task's --verify gate
python -I $S/fan.py fold --wave 0 --done-only # re-verifies every close, writes FOLD.md
python -I $S/fan.py archive-args && python -I $S/fan.py doctor
```

A CLI host (`qodercli` / `claude` / `cursor-agent`), where `hosts.py` stands in for the three MCP call
sites. `SKILL_DIR` is the install folder; run from the project root and `--root` is optional because
both engines walk up to find `.fanout`:

```bash
python -I "$SKILL_DIR/scripts/hosts.py" detect                 # HOST bin=… ready=yes|no
python -I "$SKILL_DIR/scripts/hosts.py" verify --host claude    # FLAG lines; exit 2 = binary absent
python -I "$SKILL_DIR/scripts/hosts.py" build  --task T01 --host claude
python -I "$SKILL_DIR/scripts/hosts.py" launch --task T01 --host claude
python -I "$SKILL_DIR/scripts/hosts.py" reap   --task T01        # TASK=… state=… exit=…
python -I "$SKILL_DIR/scripts/hosts.py" chase  --task T01 --text "the handoff has no VERIFY line"
python -I "$SKILL_DIR/scripts/hosts.py" stop   --task T01        # SIGINT → SIGTERM → forced kill
python -I "$SKILL_DIR/scripts/fan.py"   done --task T01 && python -I "$SKILL_DIR/scripts/fan.py" fold --wave 0 --done-only
```

What each leg prints, and where a CLI child's output lands (all under `.fanout/<run>/`:
`prompts/<id>.txt`, `logs/<id>.out.jsonl`, `logs/<id>.err.txt`, `pids/`, `handoff/<id>.md`,
`hosts-verify.json`), is [hosts.md](hosts.md). Exit codes are stable because CI greps them: **0** the
thing happened · **1** an assertion or verification failed (also an unknown `--host`) · **2** the host
binary is absent · **3** no `.fanout` run or no such task. `--host auto` walks
`qoder, qodercli, claude, cursor, mock` and takes the first ready one; `qoder` counts as ready only
with `FANOUT_QODER_MCP=1`, and a binary off `PATH` is pointed at with `FANOUT_BIN_<HOST>=<path>`.

## `docs/banner.png`

The header art is the one image in `docs/` that is not drawn by a script. It came from Qoder's
`ImageGen` at 1792x1024 and was resized to 1200 px wide with Pillow; the prompt and the palette
decision are kept in `docs/banner-prompt.md` at the repo root so a contributor can regenerate a
variant. It illustrates the loop; it is not a screenshot, and the four real frames are
`docs/board-run.png`.
