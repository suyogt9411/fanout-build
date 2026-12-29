# Host runbooks — running the same loop on every surface

`SKILL.md` holds the decision procedure; this file holds the per-host commands. The loop
(init → brief → task/plan → dispatch → close → fold → cleanup) and the transport (files under
`.fanout/<run>/`, never chat text) are identical everywhere. Only four things move per host:
**how a child is started, how it is followed, how it is stopped, what it is called.** Those are
`scripts/hosts.py`. Every flag line below is either the exact `ARGV=`/`COMMAND=` shape
`hosts.py build` printed on the build box, or it is documentary from
[host-facts.md](host-facts.md) and marked `unverified`.

## Conventions

`$SKILL_DIR` is the folder holding `SKILL.md` — `~/.qoder/skills/fanout-build` for a Qoder user
install, `.claude/skills/fanout-build` for a project install ([host-facts.md](host-facts.md),
row "Claude Code CLI" / "Qoder"). Run everything from the project root; `--root` is then optional
because both engines walk up to find `.fanout`.

| shell | resolve + call |
| --- | --- |
| Git Bash | `SKILL_DIR=~/.qoder/skills/fanout-build`; `python -I "$SKILL_DIR/scripts/hosts.py" <cmd>` |
| PowerShell | `$SKILL_DIR = "$env:USERPROFILE\.qoder\skills\fanout-build"`; `python -I "$SKILL_DIR\scripts\hosts.py" <cmd>` |

Exit codes are stable because CI greps them: **0** the thing happened · **1** an assertion or
verification failed (also an unknown `--host` name) · **2** the host binary is absent · **3** no
`.fanout` run or no such task (`ERROR kind=no-run|no-task`, never a traceback). Read them with
`$?` in bash, `$LASTEXITCODE` in PowerShell.

`--host auto` walks `qoder, qodercli, claude, cursor, mock` and takes the first ready one; `qoder`
counts as ready only with `FANOUT_QODER_MCP=1` set, so an unconfigured box picks `qodercli` or
falls through to `mock`.

| host | kind | binaries probed, in order | what `launch` does | where the transcript lands |
| --- | --- | --- | --- | --- |
| `qoder` | mcp | — | prints the `create_chat_session` args, spawns nothing | the Desktop app's own session store |
| `qodercli` | cli | `qoder` | detached child, prompt on stdin | `.fanout/<run>/logs/<id>.out.jsonl` + `.err.txt` |
| `claude` | cli | `claude` | detached child, prompt on stdin | same, plus Claude Code's own session store |
| `cursor` | cli | `grok`, `agent`, `cursor-agent` | detached child, prompt on stdin | same, plus the CLI's own session store |
| `mock` | test | the current interpreter | detached **test double** that writes a handoff and nothing else | `.fanout/<run>/mock/<id>.py` |

## Qoder

The Desktop path is the one already in `SKILL.md`: the agent calls the MCP tools. `hosts.py` adds
nothing to it except the printed argument list, which is useful when you want the exact
`create_chat_session` payload without `fan.py dispatch`'s prose around it.

```bash
python -I "$SKILL_DIR/scripts/fan.py"   init --name app --kind code --max-parallel 4
python -I "$SKILL_DIR/scripts/fan.py"   task --id T01 --title "T01 offline suite" \
  --owns src/a.py --accept "pytest -q tests/test_a.py"
python -I "$SKILL_DIR/scripts/fan.py"   plan                    # exit 1 on COLLISION or a cycle; fix both here
python -I "$SKILL_DIR/scripts/watch.py" up                      # paste the node_repl lines
FANOUT_QODER_MCP=1 python -I "$SKILL_DIR/scripts/hosts.py" build --task T01 --host qoder
#   TOOL mcp__builtin__create_chat_session   ARGS {…}   NEXT … fan.py sent --task T01 --session qoder:<sessionId>
python -I "$SKILL_DIR/scripts/fan.py"   sent --task T01 --session qoder:<returned sessionId>
python -I "$SKILL_DIR/scripts/hosts.py" launch --all-ready --host qoder   # prints calls, starts nothing
# supervise: callbacks + watch.py emit; follow-up: send_message_to_chat_session; stop: stop_chat_session
python -I "$SKILL_DIR/scripts/fan.py"   done --task T01
python -I "$SKILL_DIR/scripts/fan.py"   fold --wave 0 --done-only
python -I "$SKILL_DIR/scripts/fan.py"   archive-args            # then watch.py down
```

PowerShell differs in two places only — the environment variable and the path separator:

```powershell
$env:FANOUT_QODER_MCP = "1"
python -I "$SKILL_DIR\scripts\hosts.py" build --task T01 --host qoder
Remove-Item Env:FANOUT_QODER_MCP
```

`hosts.py launch --all-ready --host qoder` cannot make the tool call for you — a Python process has
no MCP connection. It prints `LAUNCH T01 pid=none host=qoder kind=mcp log=none`, which is the
signal to issue the calls yourself. `--dry` writes nothing at all, so it is the safe way to read the
argv before a real dispatch.

### Qoder CLI (`qodercli`)

The same skill through the `qoder` binary: no MCP tools, one headless child per task. This is the
only CLI host that was installed on the build box, so its flags are runtime-probed, not cited.

```bash
python -I "$SKILL_DIR/scripts/hosts.py" verify --host qodercli   # 11 flags ok, --max-turns MISSING(optional)
python -I "$SKILL_DIR/scripts/hosts.py" launch --all-ready --host qodercli
python -I "$SKILL_DIR/scripts/hosts.py" reap                     # one line per tracked task
python -I "$SKILL_DIR/scripts/fan.py" done --task T01 && python -I "$SKILL_DIR/scripts/fan.py" fold --wave 0 --done-only
```

`launch` builds `qoder -p -o json --permission-mode accept_edits --allowed-tools
Read,Edit,Write,Glob,Grep,Bash` with the prompt on stdin, from the default scoped permission set in
`HOSTS["qodercli"].defaults`. `--force` swaps to `--dangerously-skip-permissions` and drops
`--permission-mode`/`--allowed-tools` so the child reads one instruction, not two — that is the
blanket option, so it is opt-in per launch, never a default. `verify --host qodercli` exits 2 on a
box without the binary.

## Claude Code

Skill folders, packaging and the headless flag set come from [host-facts.md](host-facts.md)
(`~/.claude/skills/<name>/SKILL.md`, `.claude/skills/<name>/SKILL.md`, plugin via
`.claude-plugin/plugin.json`). `claude` was **not installed** on the build box, so
`detect` prints `HOST claude bin=absent kind=cli ready=no` and `verify --host claude` exits 2 —
every flag line below is `unverified` against a live binary and each one is gated by the probe.

```bash
python -I "$SKILL_DIR/scripts/fan.py"   init --name app --kind code --max-parallel 4
# fill brief.md, then: task … / plan … (identical to Qoder)
python -I "$SKILL_DIR/scripts/hosts.py" verify --host claude --refresh   # exit 2 = binary absent
python -I "$SKILL_DIR/scripts/hosts.py" build  --task T01 --host claude  # prints ARGV + COMMAND
python -I "$SKILL_DIR/scripts/hosts.py" launch --all-ready --host claude
python -I "$SKILL_DIR/scripts/hosts.py" reap   --task T01                # state=finished when the handoff lands
python -I "$SKILL_DIR/scripts/hosts.py" chase  --task T01 --text "the handoff has no VERIFY line"
python -I "$SKILL_DIR/scripts/hosts.py" stop   --task T01
python -I "$SKILL_DIR/scripts/fan.py"   done --task T01
python -I "$SKILL_DIR/scripts/fan.py"   fold --wave 0 --done-only
python -I "$SKILL_DIR/scripts/fan.py"   doctor
```

What `launch` sends, once `--help` proves each spelling: `claude -p -o json` shape is
`--output-format json --permission-mode acceptEdits --permission-prompts none --allowedTools
Read,Edit,Write,MultiEdit,Glob,Grep,Bash`, prompt on stdin. The permission pair is the whole
unattended story — `--permission-prompts none` makes Claude Code **deny** instead of hanging an
orphaned child on a prompt nobody can answer. `hosts.py` has no blanket-approval flag for this host;
`--force` therefore changes nothing on claude and is not a way to widen it. Follow-up uses
`--resume <session_id>`; the id is read out of the result JSON under `session_id`, and a child that
printed no result object reports `RESULT=no-json-result` rather than an invented id.

Stop is documented on this host and nowhere else: SIGINT ends the turn **and still records the
result**, SIGTERM exits 143 with the turn unfinished and **no result**, and it also kills the Bash
process tree. That is why `stop` walks SIGINT → wait → SIGTERM → wait → force, then reads the verdict
back off disk. Cleanup: `claude plugin uninstall <name>@<marketplace>`, or delete the skill folder,
which the live session picks up.

PowerShell: same commands, and **do not paste the `COMMAND=` line** — it is `cd /d … && "claude" -p …
< prompts\T01.txt`, i.e. cmd.exe syntax, and PowerShell has no `<` redirection. Either run it in
cmd.exe or use `hosts.py launch`, which opens the prompt file as the child's stdin with
`shell=False` and needs no redirection in any shell.

## Cursor

Two surfaces, one host name. The **Agents Window** (editor) has no documented local programmatic
dispatch, follow-up or stop — `unverified` in [host-facts.md](host-facts.md) items 3 and 4 — so
`hosts.py --host cursor` drives the **terminal** surface. Its current published binary is `grok`, the 2.4
changelog calls it `agent`, and `cursor-agent` is legacy; the names disagree in the vendor sources,
so `detect` probes `grok`, then `agent`, then `cursor-agent` and uses whichever exists. None was
installed on the build box: `HOST cursor bin=absent … ready=no`, `verify --host cursor` exits 2, and
**all** flags below are `unverified`.

```bash
python -I "$SKILL_DIR/scripts/fan.py"   init --name app --kind doc --max-parallel 3
python -I "$SKILL_DIR/scripts/hosts.py" detect                  # which candidate resolved
python -I "$SKILL_DIR/scripts/hosts.py" verify --host cursor    # exit 2 until one is on PATH
python -I "$SKILL_DIR/scripts/hosts.py" build  --task T01 --host cursor
python -I "$SKILL_DIR/scripts/hosts.py" launch --all-ready --host cursor
python -I "$SKILL_DIR/scripts/hosts.py" reap
python -I "$SKILL_DIR/scripts/hosts.py" chase --task T01 --text "re-emit the handoff with FILES absolute"
python -I "$SKILL_DIR/scripts/fan.py" done --task T01
python -I "$SKILL_DIR/scripts/fan.py" fold --wave 0 --done-only
```

The argv is `grok -p --output-format json` plus, only when `--help` showed them, `-r <sessionId>`
for a follow-up turn, `-s`/`--session-id` to pin one, `--model`, `--max-turns`, `--allow`/`--deny`
rules, `--cwd`. Unattended approval is `--always-approve` (alias `--yolo`) and `hosts.py` emits it
**only** when you pass `--force`. The blanket legacy spellings `-p/--force`, `--approve-mcps`,
`--stream-partial-output` are registered as optional-only: a third-party write-up is not a source a
launcher trusts, so they appear if and only if the binary's own `--help` prints them. Two things
that will bite a hand-written driver: the session id key is **`sessionId`** (camelCase), not
Claude's `session_id` — `reap` reads each host's own keys — and no signal contract is published, so
`stop` uses the same escalation as claude and the truth comes from the result JSON or the handoff
file, never from the signal that supposedly landed. Cleanup: `grok sessions delete <id>`,
`grok export <id>`, `grok worktree rm|gc`; skill folders live in `~/.grok/skills/` and
`~/.agents/skills/`.

PowerShell: install line is `irm https://x.ai/cli/unified/install.ps1 | iex`, and the vendor
requirements list "On Windows, use PowerShell or WSL" — a Windows-native binary is **not asserted**
by the docs, so on this OS expect `ready=no` for cursor until `--help` proves otherwise. Quoting is
the same as the claude section above; the `-c`/`-r` forms need no shell redirection when you go
through `launch`.

## No host / fallback

`detect` printing `ready=no` for every `kind=cli` host is the **correct** answer on a box with no
agent CLI, not a failure to work around:

```
HOST qoder  bin=absent kind=mcp  ready=no   note=set-FANOUT_QODER_MCP=1-when-the-agent-really-has-…
HOST claude bin=absent kind=cli  ready=no   note=not-on-PATH
HOST cursor bin=absent kind=cli  ready=no   note=not-on-PATH
HOST mock   bin=<python> kind=test ready=yes note=test-double-not-an-agent
```

Three honest moves, in this order:

1. **Stay on the host you are in.** If `fan.py dispatch` printed `create_chat_session` args, you are
   inside Qoder Desktop — use the MCP path and ignore `hosts.py` for dispatch.
2. **`Agent` subagents**, when the wave is 1–2 units or needs tight back-and-forth. Same context
   saving, no session lifecycle, cheaper; that is already the `SKILL.md` rule for small splits.
3. **`--host mock`** to prove the *plumbing* — dispatch → launch → reap → done → fold → doctor — with
   no agent binary. The mock is a generated Python worker that writes a valid handoff and a JSON
   result object and does **no work**. It is `kind=test`; a run built on it is never evidence that a
   task got done, so do not fold a mock wave into a delivery, and do not let a mock `FOLD.md` stand
   in for a real one. `hosts.py selftest` is the sanctioned use.

`stop` on a task that was never launched prints `STOP T01 pid=none signal=0 action=noop
note=child-never-launched` and exits 0 — the fallback path is meant to be idempotent.

## MCP-only steps → hosts.py equivalents

| Qoder step | CLI-host equivalent | note |
| --- | --- | --- |
| `create_chat_session` | `hosts.py launch --task T` / `--all-ready` | prints `LAUNCH T pid=N host=X kind=cli log=…`; `sent` is written for you as `<host>:<pid>` |
| `wait_chat_sessions` | `hosts.py reap [--task T]` | one-shot verdict `TASK=T state=running\|finished\|dead-unclean\|not-launched host_session=… exit=…`, then a `REAP finished=1` tally |
| callbacks + `watch.py emit` | `reap` emits the board lines itself | `report` when a handoff lands, `attention` on `dead-unclean` — the board still fills with no live session |
| `send_message_to_chat_session` | `hosts.py chase --task T --text "…"` | resumes the stored session when the host's resume flag is proven, else relaunches a fresh child whose prompt is `fan.py`'s dispatch bytes + your text + the previous handoff |
| `read_chat_session` | **no adapter needed** | the child's own output is already files: `.fanout/<run>/logs/<id>.out.jsonl`, `<id>.err.txt`, `handoff/<id>.md` |
| `stop_chat_session` | `hosts.py stop --task T` | SIGINT → SIGTERM → forced kill; Windows walks CTRL_BREAK → `taskkill /T` → `/F`; ends with `FINAL reap-state=…` |
| `rename_chat_session` | nothing to rename | a CLI child has no chat title; the handle is `run.json`'s `host`/`pid`/`hostSession` per task, which only `hosts.py` writes |
| `manage_app_setting` → archive | **no CLI equivalent** | there is no session store to archive into; the transcript is a local file under the run dir, plus each CLI's own store (`~/.claude/…`, `~/.grok/…`). Cleanup = delete those per [host-facts.md](host-facts.md)'s Stop/Cleanup column |

Poll with `reap`, not a sleep loop: each call costs one subprocess and writes a verdict you can act
on, while a spin wastes the context you fan-out was supposed to save. `reap` is idempotent and
re-reads the tree, so calling it once per supervising turn is the cadence.

## What it costs

- **Qoder Desktop**: every worker is a billed conversation against your plan, which is why
  `SKILL.md` starts at 4 parallel and raises only to the number of units that are actually ready.
- **Claude Code**: a `claude -p` run against your own subscription or API key. With
  `--output-format json` the result object carries `total_cost_usd` plus a per-model breakdown
  (client-side estimates) — `reap` echoes it as `cost=…` on the `RESULT` line. Treat `is_error` as the
  success test, not `subtype`.
- **Cursor/Grok CLI**: `reap` prints `cost=None` unless the child's JSON happens to carry one of the
  cost keys it scans; the vendor page documents `sessionId` only, so a Cursor cost field is
  `unverified` ([host-facts.md](host-facts.md) item 7). Read the spend on the vendor's own usage
  surface and check the `exit=`/`handoff=` fields on the indented `reap` line — those are the
  ground truth on this host.
- **Mock**: no inference at all, which is exactly why it proves plumbing and nothing else.

## Unverified, and why

1. `claude`, `grok`, `agent`, `cursor-agent` were never run on the build box, so no claude/cursor
   flag line here has runtime proof behind it. `hosts.py verify --host <claude|cursor>` exits 2 and
   `launch` refuses. The mock host is the only end-to-end evidence in this run
   ([host-facts.md](host-facts.md) item 9).
2. Cursor's binary name is contested between the current docs (`grok`) and the 2.4 changelog
   (`agent`); `cursor-agent` appears on no reachable first-party page (item 4).
3. `-p/--force`, `--approve-mcps`, `--stream-partial-output`, `--mode=plan|ask`, `--list-models`,
   `agent resume` are third-party spellings, absent from the current reference page (item 5). They
   stay optional-only in the table and are dropped unless `--help` names them.
4. The Cursor JSON key set beyond `sessionId`, and any SIGINT/SIGTERM contract for `grok -p`, are
   undocumented (item 7) — the stop escalation is inherited from claude and the verdict is read from
   disk.
5. Claude's project-skill path is stated by the CLI docs; the **desktop app** page never names it
   (item 1) and exposes no call-in API for follow-up or stop (item 2), so the desktop app is not a
   fan-out host: run the CLI headless instead.
6. Which Qoder folder wins on a name clash is contradicted between the vendor's two pages (item 8);
   do not install a same-named skill at both levels.
