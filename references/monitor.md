# Monitor board

`scripts/watch.py` + `scripts/monitor.html` turn a run's own files into one visible surface:
the app name, a face and a jar per worker session, the wave lanes, the worker feed, and the
exact commands
the main chat owes. The orchestrator reads the board; the user never opens a sub-session
to ask "how far along".

## Commands

```bash
W="$SKILL_DIR/scripts/watch.py"
python -I $W up                     # detached server; prints URL + pid, exit 0
python -I $W url                    # URL if /healthz answers, else "DOWN", exit 1
python -I $W state [--json]         # text board on stdout, no server at all
python -I $W status [--json]        # alias of state, same bytes
python -I $W emit --task T01 --kind ack --text "loaded brief, 1 file owned"
python -I $W serve --port 8787      # foreground (a human runs it by hand)
python -I $W down                   # taskkill /T /F the pid, drop the pidfile
python -I $W check                  # docs-vs-code gate, needs no run
python -I "$W/../jar.py"            # ink sweep: every card text vs every hue, exit 0 = AA
python -I "$W/../snap.py" --port 63161 # board PNG through headless Chrome (no browser panel)
node "$W/../motion.js" --port 63161    # 4 jar states + contrast readback, exit 0 = MOTION fail=0
```

`check` is the reason these pages can be trusted: it re-reads `watch.py`, `monitor.html`,
`SKILL.md` and this file and fails (exit 1) on any of them claiming a surface the code does not have
— an op missing from SKILL.md's list, a `--kind` outside `KINDS`, a percent that is not the code's
`FLOOR`, a route the handler never serves, a `waitFor`/`#id` hook the board stopped rendering, a
`--idle` default the docs misquote. Run it after editing either page; `CHECK pass=N fail=0` is the
green state (38/0 as of 2026-12-28). HTTP is three routes: `/` (the board), `/api/state`, `/healthz` — `status` is a command
name, not a path; asking for it as a URL answers 404, measured on run `20261228-180202-qoderlocal`.

`--root` is optional everywhere (walks up to `.fanout`, same rule as `fan.py`), `--run` defaults
to `.fanout/latest`. `up` picks a free port when `--port 0` (the default) — the port is random,
so get the URL from `up`/`url`, never assume 8787.

`up` is also the enforcement point: it prints the four `node_repl` lines below verbatim (with the
live URL filled in) on both the fresh-start and the `MONITOR ALREADY UP` path, and it names any
hand-rolled board sharing the run dir. Measured on `20261228-184634-siphon`:

```
MONITOR ALREADY UP  http://127.0.0.1:63161/  pid=16424
  open  paste into node_repl (Qoder in-app browser, never an external one):
  NOTE  hand-rolled board in the run dir (dashboard.html, dashboard.py, watch.py) - superseded
        by this one; stop regenerating it and let the operator delete it.
```

That run had a static `dashboard.html` opened through `file://` in Chrome — a table of
TASK/STATE/TITLE/CODE/TESTS columns that never updates, has no per-task percent, no feed, no owed
calls and no owned-file liveness. It is the failure `SKILL.md`'s "Never build your own board."
paragraph exists to stop. The skill's board is the served one; a generated page is a snapshot.

Files it owns, all inside `.fanout/<run>/`: `monitor.json` (pidfile: pid, port, url, root, run,
idle, started), `monitor.jsonl` (the emit channel), `monitor.log` (the server's stdout+stderr —
read this when `up` fails). It writes nothing else and never touches `run.json`, `log.jsonl`,
`handoff/` or the project tree.

## Progress model

Derived from fan.py state only. The footer prints the ramp reference so no number is magic.

| status | pct | meaning |
| --- | --- | --- |
| `ready`, `blocked` | 0 | no session yet |
| `dispatched` | 8 → 97 | `create_chat_session` returned, worker has not acked |
| `running` | 35 → 97 | ramp = `elapsed / p50(sent→closed of ≥3 closed tasks, else 600s)` |
| `attention` | 55 → 97 | prompt/question pending; ramp held, never past 97 |
| `partial` | 85 | closed with a red or missing verify gate |
| `done` | 100 | `fan.py done` went green — the only source of a 100 |
| `failed` | 100 | terminal, rendered red |

Flags on a card: `needs_attention` (fan.py status), `worker_asks` (an `attention`/`question`/
`blocker` emit), `handoff_ready` (handoff file already carries `STATUS:` → floors the card at 88
and the owed-next column prints `fan.py done`), `stale`, `writing`, `verify_red`, `drift`,
`moved_after_close` (an owned file's mtime passed `verified_at` — the same thing `fan.py doctor`
WARNs on).

**Liveness reads three sources, not just the log.** `last` for a card is the newest of its last
`log.jsonl` event, its last `monitor.jsonl` emit, and the mtime of any file in its `--owns` set —
`WRITE_LIVE = 180.0` s. A worker that is heads-down editing files without touching `fan.py` still
reads alive, which is the common case: on run `20261228-184634-siphon` at 19:49, `T04`, `T06` and
`T08` were `97.0 / 97.0 / 43.9%` all carrying `writing` on file mtime alone (last log event 11 min
old), while `stale` — no event of any kind for `--idle` seconds, default 900 — would have tripped on
the log line alone. The card dots show the raw
numbers behind the flag: `write 1m41s` (age of the newest owned-file mtime) and `3/4 on disk`
(owned files that exist; amber when one is still missing, so a `running` card with `0/2 on disk`
says "it has shipped nothing yet" without opening the session).

`emit` is display-only: it can add a flag and a report line — labelled `said:` while the worker's
session is live (`dispatched`/`running`/`attention`) and `note:` when it is queued or closed, so a
report never impersonates progress — and it cannot make a card green or move it past 97. Hand-wiring `run.json` to paint progress is the failure mode this whole design exists
to prevent.

## The card skin

The header names the **app**, not the run: `build()` publishes `run.app` from `app_name()`, which
prefers `fan.py --name`, falls back to the `run.json` `root` basename, and only then the run id —
on a live run `20261228-184634-siphon` that reads `Siphon` with the run id demoted to a dim
suffix. `#appName`, `#runId`, `#brandMk` and `document.title` all follow it, so two runs of the same
project are told apart by their name, and the tab title the browser shows is `<App> // fanout control`.

Each task gets a **procedural face**: `fnv(id)` seeds a radial-harmonic blob (48 points, R 11.5,
two low-amplitude harmonics) drawn twice — flat hue, then a shared `<radialGradient id="gel">` for
the gel highlight — with two ellipse eyes, a catchlight each and a per-id blink delay. Faces are
`aria-hidden`; the card's own `aria-label` reads `T07 title, 63 percent, running`, and each card is
`tabIndex = 0` so the slosh is reachable from the keyboard.

The avatar size has **one knob**: `--face` on `:root`, and `.face` / `.face svg` both take their box
from it (`flex:0 0 var(--face)` so the column cannot be squeezed by a long title). Raising it alone is
half the win - the blob's radial harmonics peak at r 13.79 inside a 16-unit radius, so a
`viewBox="0 0 32 32"` wastes ~13% of the box as empty margin on every side. Tightening it to
`viewBox="2 2 28 28"` makes the path fill the box. Measured on rendered pixels rather than CSS math:
the opaque footprint goes 85x91 -> 111x115 device px (5 device px = 1 CSS px), **+31.0% linear,
+66.9% area**, at **zero layout cost**: flipping `--face` between 28px and 32px on the live page leaves
`.top` at 49px and the card heights identical (177-212, mean 189.7), because the text block - not the
avatar - sets that row's height. The blink then needs `transform-box:fill-box`
with `transform-origin:center` on `.eyes`: a viewBox-coordinate origin (`16px 15px`) moves with the
view box, so tightening it would have slid the pivot off the eyes.

Hue is **identity**, so it has to separate: `hueOf(id)` takes the FNV base and walks 11° steps,
keeping the candidate with the best distance from every hue already handed out (stop at 17°). The
naive version — base + 16 bumps of 29° — clustered two tasks at 2° apart; the search measures
**min pairwise separation 18° across 15 tasks**, memoised so a card keeps its colour for the run.

The **progress jar** is the risky part and it nearly shipped unreadable. A bright `hsl(H 84% 62% /
.30)` field behind the labels measured 1.01:1 for the 10px `--dim` meta rows — a wide coloured
wash always lifts the panel's luminance, and on `rgb(15,22,34)` the whole budget for 4.5:1 on a
mid-grey label is +0.0071 relative luminance. So the liquid is **constant luminance**: `inkFor(hue)`
bisections the HSL lightness until the colour's relative luminance is 5.5%, at 86% saturation. Hue
carries identity, brightness never touches it, and the CSS only multiplies that solved lightness
(1.16 at the surface, 1.14/1.10 on the two wave layers, 0.82 at the bottom). Yellow solves to
`rgb(73,67,6)`, violet to `rgb(48,16,207)`, blue to `rgb(9,67,124)` — unmistakably different fluids
that are provably the same darkness. The bright, saturated water lives in the **capillary tube** in
the 22px left gutter (`.tube`, `.cap`, three bubbles) where no glyph ever sits, which is also what
`--fl` (registered `@property --fl`) drives.

**Snapshotting the skin.** The chat's in-app Browser refuses a screenshot while its surface is
hidden (`NATIVE_BROWSER_VIEWPORT_UNAVAILABLE, visible=false, attached=false`), which is the normal
state of a background orchestrator turn, so `scripts/snap.py` renders the same URL through headless
Chrome/Edge with `--virtual-time-budget` (the page polls every 1.5s, so a budget under ~4s captures a
board with no state) and fails if the PNG is under 20 KB — an empty frame must not pass as a picture.
`scripts/motion.js` goes further: it attaches over CDP (`--remote-debugging-port`), scrolls the
least-full card into view (a clip outside the viewport silently returns a 2 KB blank), sets the hover
properties, dispatches the slosh, and writes `f1..f5.png` + `facts.json` with the computed
`--amp/--tilt/--fl/--ink`, the `.wv` transform matrix, and every in-card text ratio measured against
the gradient pixel behind it. It is a regression test, not a screenshot: it fails if hover leaves the
matrix unchanged, if the click does not start `slosh`, if the entrance animation replays afterwards,
or if any slot drops below 4.5:1.`scripts/motion.js` goes further: it attaches over CDP (`--remote-debugging-port`), scrolls the
least-full card into view (a clip outside the viewport silently returns a 2 KB blank), sets the hover
properties, dispatches the slosh, and writes `f1..f5.png` + `facts.json` with the computed
`--amp/--tilt/--fl/--ink`, the `.wv` transform matrix, and every in-card text ratio measured against
the gradient pixel behind it. It is a regression test, not a screenshot: it fails if hover leaves the
matrix unchanged, if the click does not start `slosh`, if the entrance animation replays afterwards,
or if any slot drops below 4.5:1.

A readback taken **inside the chat panel** is not the same measurement. While the surface is hidden
(`document.visibilityState === "hidden"`, which is what `activate()` still leaves it at), Chrome does not
advance CSS animations, so every card sits frozen at the first `pop` keyframe: `opacity:"0"`,
`transform:matrix(0.93,0,0,0.93,0,12)`, `dataset.pop` unset, and `getBoundingClientRect()` returns the
*scaled* box - `29.76` for a `32px` `--face` (offsetWidth still reports 32). The reveal plays the moment
the tab is shown, which is the intended staggered entrance, so the behaviour stays; but any pixel or
opacity number must come from a real visible Chrome (`snap.py` / `motion.js`), not from the panel.

That last assertion exists because of a defect the still images could not show. `.card` carries
`animation:pop .45s ... both` for its entrance and `.card.slosh` overrides `animation` for the slosh;
when the slosh ended and the class dropped off, the base name came back and Chrome **replayed the
entrance** — `animationend` list `["slosh","pop"]`, and mid-replay the card sat at `opacity: 0` with
`transform: matrix(0.93,0,0,0.93,0,12)`. Every click made the card vanish and jump. Fixed with
`.card[data-pop]:not(.slosh){animation:none}` plus `dataset.pop = "1"` on the pop's own
`animationend`; `:not(.slosh)` keeps the slosh rule reachable at the same specificity. Measured after
the fix: `ends:["slosh"]` only, `anim:none`, `opacity:1`, `transform:none`.

That required lifting the card's own text set — `--c1/--c2/--c3` plus `--am2/--bl2/--vi2/--rd2` and
the `AC2` status map — because no mid-grey can survive a coloured field: `.pill`/`.nums b` take
`--ac2`, `.meta`/`.dot`/`.nums em` take `--c3`, `.own`/`.nums .r` take `--c2`, and the tinted pills
and dots sit on a dark plate (`color-mix(... , rgba(6,9,16,.5))`) so their accent text gains margin.
`--dim`/`--dim2` stay outside the cards, and `--dim2` went `#4d5c72` → `#6f8298` (2.67:1 → 4.60:1) —
a fail that predates the jar and is now fixed. The guarantee ships inside the skill as `scripts/jar.py` — it parses the served
file's own multipliers, saturation, luminance target and hexes and sweeps 360 hues x 5 bands x 12
text colours (`JAR fail=0`), and a `getComputedStyle` audit of the live 15-card board found the worst text
at **4.73:1** (`--bl2` numeral on a magenta liquid). Hover sets `--amp:1.7/--tilt:2.1`, click and
Enter/Space run the damped `slosh` keyframes, and `prefers-reduced-motion` kills the flow, blink,
bubble, bob and slosh animations plus the height/level transitions.

## Report kinds

`note ack turn attention question blocker report verify shell`. Use `ack` for the worker's first
line after dispatch, `turn` for each completed turn (`--text "turn 4: <what shipped>"`),
`question`/`attention` for a callback that needs the operator, `blocker` for a run-level obstacle
(`--task` optional), `report` for a handoff summary, `verify` for a gate result line. The newest
report per task becomes the card's `said:` row and the feed's top entry; run-level reports appear
in the feed only.

## The owed-next column

`moves` are the calls the main chat has not made yet, derived from the same state as the cards:
`dispatch` for a `ready` task whose deps are all closed, `done` for a card carrying `handoff_ready`,
`read_chat_session` for `attention`, a re-`dispatch` for `failed`, `sent` for an active task with no
session recorded, one `wait_chat_sessions` for the live set, `archive-args && doctor` when nothing is
open. The fold line is **watermarked**: `fan.py fold` rewrites `FOLD.md` whole and logs
`fold bytes=N`, so `fan.py fold --wave W --done-only` shows only when a task in that wave closed
*after* max(`FOLD.md` mtime, the newest `fold` log line) — that watermark is `summary.foldWatermark`
(epoch seconds, `0` = never folded) and `fold.watermark` (formatted, present when `FOLD.md` exists). A wave that is already folded stops asking. Before the watermark the line was permanent:
measured on run `20261228-184634-siphon` at 20:02, 90 s after its own fold, still owed. A `fan.py done`
that re-verifies a closed task pushes `verified_at` past the fold and re-arms the line — wave 0 of the
same run did exactly that at 20:13. `watch.py check` runs those three cases as assertions against
`next_moves` directly, so the rule cannot be silently deleted.

## Open it in Qoder's in-app browser (verified 2026-12-28)

Through the persistent `node_repl` tool, from the orchestrator chat:

```js
var { createBrowserAgent } = await import('@qoder-space/in-app-browser');
var iabAgent = await createBrowserAgent();
var iabBrowser = await iabAgent.browsers.get('in-app');
var iabTab = await iabBrowser.tabs.new();
await iabTab.goto('http://127.0.0.1:62072/');          // the URL watch.py up printed
nodeRepl.write(await iabTab.automation.waitFor(['AGGREGATE PROGRESS'], 12000));
```

Read it back without touching the panel — every hook below is a real node in `monitor.html`:

```js
nodeRepl.write(await iabTab.automation.evaluateScript(`() => ({
  cards: document.querySelectorAll('#grid article').length,
  aggregate: document.querySelector('#aggRing i').textContent,
  open: document.querySelector('#counts').textContent.replace(/\\s+/g,' ').trim(),
  feed: [...document.querySelectorAll('#feed li')].slice(0,3).map(e=>e.textContent.replace(/\\s+/g,' ').trim()),
  owed: [...document.querySelectorAll('#moves li')].map(e=>e.textContent.trim()),
  writing: [...document.querySelectorAll('#grid .dot')].filter(d=>/^write /.test(d.textContent)).length,
  reps: document.querySelector('#reps').textContent
})`));
```

Pass the function as a single-line string when the cell parser rejects nested template literals —
`var fn = '() => ({…})'; await iabTab.automation.evaluateScript(fn)` works every time.

Measured on a live run `20261228-184634-siphon` at 19:50 — tab title `fanout // control`,
`poll 1.5s · live`, `evaluateScript` → `{cards:15, aggregate:"51%", open:"3SENT6READY6DONE15TOTAL9OPEN",
feed:["19:50:10done T06 status=done verify=pass", …], owed:["fan.py dispatch --task T11",
"wait_chat_sessions(ids=dc6deba2,2c75b418,0a11f0d5, timeoutMs=0)"], writing:2, reps:"0"}`. The feed's
top row was a worker closing green 12 seconds earlier, which is the whole point: nobody opened a
sub-session to find out. Measured on a 15-task seeded run, `waitFor` resolved, `evaluateScript` returned
`{cards:15, aggregate:"52%", …}`; after one `fan.py task` + `plan` the same tab reported
`{cards:16, t16pct:"40.3"}` with no reload, because the 1.5 s poll picks new sessions up on its
own. On a cold-start 3-task run the same readback returned
`{cards:3, rows:["T01:38.6:said","T02:0.0:note","T03:0.0:-"], owed:["fan.py sent --task T01 --session <sessionId>"]}`
— `said` on a live worker, `note` on a queued one, so a report never impersonates progress.

**Screenshots are best-effort, DOM readback is not.** With the Browser panel visible,
`take_screenshot` with `filePath` produced a 1200×849 PNG of the live board. Once the tab had no
visible surface the same call failed with `NATIVE_BROWSER_VIEWPORT_UNAVAILABLE … visible=false,
viewport=0x0`, and neither `activate()` nor `select_page {bringToFront:true}` unlocked it. Verify
facts with `evaluateScript`/`waitFor` (no surface needed) and treat a screenshot as a bonus.
Reuse one tab per run: SDK tabs are capped at 8 per chat, 32 globally. To reuse a tab,
`browser.tabs.list()` returns plain `{id, title, url}` descriptors — not Tab objects — so
`tab.goto(...)`/`tab.automation` on one fails with `TypeError: boardTab.goto is not a function`.
Pass the descriptor's `id` to `tabs.get(id)` to get a real Tab. Hit on run `20261228-184634-siphon`
at 20:02 while staying inside the 8-tab cap.

## Lifecycle facts (measured)

- `up` spawns with `DETACHED_PROCESS|CREATE_NEW_PROCESS_GROUP` and **survives across separate
  tool calls**: started in one Bash call, `/healthz` and `/api/state` answered in the next,
  6 minutes later, and the in-app tab polled it for the rest of the session. A server started as
  `python … &` inside a Bash call does *not* survive that call — use `up`.
- `up` is idempotent: it probes the pidfile's port first and prints `MONITOR ALREADY UP` instead
  of starting a second server. A stale pidfile (dead pid, port taken by nothing) is replaced.
- `down` kills the process tree, removes `monitor.json`, and reports `still_serving=False`.
  `monitor.jsonl` and `monitor.log` stay for the record.
- With the server gone the board freezes on its last state, the live dot turns red, and the
  footer reads `retrying · Failed to fetch` — it resumes on its own when `up` runs again.
- `state` needs no server: same numbers, text form, safe to paste into a chat reply.
- `monitor.html` is read from disk on every `/` request, so a board change needs only a reload;
  the state JSON is produced by the `watch.py` that was loaded when the server started, so a
  **`watch.py` change needs `down` + `up`**. Measured: right after `run.app` landed, a live
  `/api/state` still returned `app=None` from the pre-change process while `curl /` already served
  the new markup. Restarting on the same port keeps every open tab (it retries on its own poll).
- A `running`/`ready` task whose session was never recorded (`fan.py sent` skipped) prints
  `fan.py sent --task T01 --session <sessionId>` in owed-next instead of a `wait_chat_sessions`
  call on empty ids.
- Reads retry `run.json` up to 4 times (80 ms apart) because `fan.py` rewrites it mid-flight;
  a transient 500 on `/api/state` is retried by the UI, not shown as a dead run.

## Publishing a screenshot

`FANOUT_ANON=1` before `watch.py up` rewrites the current user's home out of every path the board
prints — the run root, the state `dir`, and each `log.jsonl` line in the worker feed — replacing it
with `~`. It is off by default because a local board has to show real paths: that is how you notice a
worker wrote outside its `--owns`. Set it when the render is going into a README, a blog post or an
issue, so the picture does not publish a username. `python -I scripts/snap.py --port <port> --out
board.png` then photographs the served page; `tools/demo.py` sets the variable for the whole run, so
`docs/*.png` in this repo are anonymous by construction.

## Teardown

`watch.py down` before `fan.py archive-args`, then close the tab
(`await iabTab.close()`). Archive does not stop the monitor, and a monitor left up keeps its
port. Permanent delete of the sessions stays the user's (Settings → Archived).
