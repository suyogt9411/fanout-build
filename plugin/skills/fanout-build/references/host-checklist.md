# Host checklist — what is proven, and what your box can prove

`scripts/hosts.py` speaks five hosts, and its flag table is **runtime-probed**: `verify` runs
`<bin> --help`, caches the verdict in `.fanout/<run>/hosts-verify.json`, and `build` drops any flag
the probe did not see. That design means the docs only ever claim what a real binary confirmed — and
it also means the table is only as wide as the machines it has been run on. Three of the five hosts
have been probed here; two have not. That is the gap, and it is a one-command job to close it.

| host | kind | proven by | needs a box with |
| --- | --- | --- | --- |
| `qoder` | mcp | the agent's own tool calls, `build`/`launch --dry` printing them | nothing — it is this app |
| `qodercli` | cli | `detect` · `verify` · `build` · `launch` · `reap` · `chase` · `stop` on the author's box | nothing |
| `mock` | test | `hosts.py selftest` (359 assertions) and `tools/demo.py`, in CI on 3.10/3.12/3.13 | nothing |
| `claude` | cli | flag lines cited from the vendor docs, probe **not** run | Claude Code installed |
| `cursor` | cli | flag lines cited from the vendor docs, probe **not** run | the Cursor CLI installed |

`grok` is documented in [host-facts.md](host-facts.md) but is not in `ORDER`: it has no published
signal contract, so nothing about it is assumed here, and `stop` reads the verdict back off disk
instead of trusting a signal.

## One command

```bash
bash tools/host_probe.sh                 # mock: the whole loop, no vendor binary, no cost, no login
bash tools/host_probe.sh claude          # detect + verify + build --dry — reads your binary, starts nothing
bash tools/host_probe.sh claude --live   # also launch/reap/chase/stop one real child (your login, your quota)
bash tools/host_probe.sh all             # every host detect reports ready=yes
```

It prints one block, ends with `PROBE verdict=pass|findings|blocked`, and pastes straight into the
issue form. Home paths are replaced with `~` (`FANOUT_ANON=1`) so a report cannot leak a username.
`--live` starts exactly one child per host and stops it; the `chase` leg stays `--dry`, so no
follow-up prompt is ever sent. Windows: Git Bash runs it as-is; the raw command list is below.

## What each leg has to show

`detect` — one line per host, and the line is the answer to "is this host usable from a shell":

    HOST claude bin=<found> kind=cli ready=yes note=flags-unprobed-run-verify

`verify` — the probe's verdict on every flag the adapter wants, then a tally:

    FLAG --output-format ok
    FLAG --permission-mode ok as=--permissionMode
    FLAG --max-turns MISSING
    VERIFY host=claude pass=5 fail=0

`build --dry` — the argv it would run, with the prompt on stdin and never in argv:

    ARGV=... COMMAND=... PROMPT-TRANSPORT=stdin note=prompt never passed as argv

`launch` / `reap` / `chase` / `stop` — the three legs an MCP host has no equivalent of:

    LAUNCH T01 pid=4136 host=claude kind=cli log=logs/T01.out.jsonl
    REAP finished=1
    CHASE T01 host=claude path=resume bytes=2726
    STOP T01 pid=4136 signal=15 note=terminated
    NOTE host=claude stop-semantics=<what the vendor documents>

## Reading a red leg

- `verify` exiting **2** with `bin=absent` is not a bug: the binary is not on `PATH`. `detect`
  printing `ready=no` is the correct answer, and the adapter's own hint is `mock`.
- `FLAG <name> MISSING` for a **required** flag exits **1** and is the single most useful thing you
  can report: the flag table names something your version does not advertise. Paste the `--help`
  block for that flag in the issue.
- `FLAG <name> MISSING(optional)` is expected on some versions and costs nothing at build time — the
  flag is dropped, and `build` prints `NOTE host=... dropped=... reason=flag-not-in-runtime-help`.
- `CHASE ... path=relaunch` where you expected `path=resume` means the resume flag did not survive
  the probe. Whether that is the vendor's change or a wrong name in the table is exactly what
  [host-facts.md](host-facts.md) needs a second data point for.
- `REAP dead-unclean=` with a handoff on disk means the child wrote its report and then died on a
  signal — the verdict is still usable, and `fan.py done` will parse it.
- `STOP ... signal=9` after `signal=2` and `signal=15` is the escalation ladder working. A card that
  stays alive through all three is a finding worth an issue.

Exit codes are part of the contract, because CI greps them: **0** the thing happened · **1** an
assertion or verification failed · **2** the host binary is absent · **3** no run or no such task.

## PowerShell (no bash)

```powershell
$S = "$env:USERPROFILE\.qoder\skills\fanout-build"     # or the repo root, if you cloned it
python -I "$S\scripts\hosts.py" detect
python -I "$S\scripts\fan.py" init --name probe --kind code --root .
python -I "$S\scripts\hosts.py" verify --host claude --root .
python -I "$S\scripts\hosts.py" build --task T01 --host claude --dry --root .
```

`verify` needs a run dir, because that is where the probe verdict is cached. `init` first, always.

## What to send back

Open **[report a host run](https://github.com/suyogt9411/fanout-build/issues/new?template=host-report.yml)**
and paste the block. The form asks for host, host version, OS, Python, the legs that ran, and the
transcript. Three things would move the docs the most:

1. `verify --host claude` on a current Claude Code — the flag table is the vendor's, not ours.
2. `verify --host cursor` plus one `--live` launch: the Cursor CLI is the only host in the table
   whose approval flag the probe has never seen, so it ships marked `unverified` and needs `--force`.
3. Any host we do not list at all. `HOSTS` is a dict and `ORDER` is a tuple; the shape of adding one
   is in [hosts.md](hosts.md), and `tools/check_repo.py` fails if a doc names a subcommand or flag
   the adapter lacks — so a new host is code plus these docs, in one commit.

A report that says "this leg is wrong" is more valuable than a report that says everything passed,
and both are welcome: the table currently has one data point per host, and one data point is what a
runtime probe is for.
