#!/usr/bin/env python3
"""hosts.py - the host adapter layer for fan-out builds.

`fan.py` is the state machine: init, task, plan, dispatch, done, fold. Files are the
transport between a worker and the orchestrator, and that does not change per host.
This file is the only place in the skill that knows how a worker child is **started,
followed, stopped and titled** somewhere other than Qoder Desktop.

  detect    which hosts could run a child on this machine
  verify    probe `<bin> --help` and report the flags that binary really accepts
  build     write the child prompt through `fan.py dispatch --out`, print the command
  launch    start a detached child (qoder: print the MCP tool call, launch nothing)
  reap      follow it: is the pid alive, did the handoff land, what did it report
  chase     one more turn: resume the session, or relaunch a fresh child
  stop      SIGINT -> SIGTERM -> forced kill (Windows: CTRL_BREAK -> taskkill /T -> /F)
  selftest  the whole loop against the `mock` test double, offline, no host binaries

Five hosts, in the order `--host auto` tries them:

  qoder     kind=mcp   Qoder Desktop conversations. This script prints the `create_chat_session`
                       arguments and starts nothing - the agent makes that tool call.
  qodercli  kind=cli   the `qoder` binary in headless mode: `-p`, prompt on stdin, `-o json`.
  claude    kind=cli   Claude Code (`claude -p`). The only host with a documented stop signal
                       contract, and the only one whose permission flags are named `--permission-mode`
                       and `--permission-prompts none`.
  cursor    kind=cli   the Cursor CLI surface, whose current published binary name is `grok`; the
                       candidates are probed in order grok, agent, cursor-agent.
  mock      kind=test  a generated test double that writes a real handoff. This is what proves the
                       loop on a machine with no agent CLI installed.

No document is trusted for a flag. `verify` runs `<bin> --help` (5 s, local, never network) and
records which spellings the binary actually advertises; `launch` refuses a *required* flag the probe
did not see and silently drops an optional one, and the argv uses the spelling that was seen (`-o`,
not `--output-format`, when that is what the help printed). Session ids are read under each host's
own key - `session_id` for Claude Code, `sessionId` for the Grok/Cursor CLI - with a generic scan
behind them, and no id is ever invented: a child that said nothing reports `no-json-result`.

Prompt text is never re-rendered here: `fan.py dispatch --task T --out <file>` owns it and
the child reads that exact bytes on **stdin** (a 39 KB prompt cannot ride in one argv
string - Windows `cmd.exe` gives up near 8 KB).

Exit codes are stable because CI greps them:
  0  the requested thing happened
  1  an assertion or verification failed (also: unknown host name)
  2  the host binary is not installed / not on PATH
  3  there is no .fanout run, or no such task in it

Run it as `python -I "$SKILL_DIR/scripts/hosts.py" <cmd>` from any shell. Stdlib only,
Python 3.10+, Windows + Linux. Machine-local paths are resolved from `__file__` at run
time and never written into this source.
"""

import argparse
import io
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FAN = os.path.join(HERE, "fan.py")
WATCH = os.path.join(HERE, "watch.py")
PY = sys.executable or "python"

# exit codes - see the docstring
E_OK, E_ASSERT, E_NOBIN, E_NORUN = 0, 1, 2, 3

ORDER = ("qoder", "qodercli", "claude", "cursor", "mock")  # also the `--host auto` order
FIXTURES = ("absent", "shim")                  # selftest-only, never listed by `detect`
CACHE = "hosts-verify.json"                    # inside the run dir, so a probe runs once
KEYS = ("host", "pid", "hostSession", "exit", "log")   # the only run.json keys hosts.py writes
GUARD = ("status", "session", "digest", "owns")        # fan.py's fields; hands off

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
HELP_TIMEOUT = 5        # `<bin> --help` must answer locally; never a network call
KILL_WAIT = 5.0         # seconds a SIGINT/CTRL_BREAK gets before escalating
BOARD_TIMEOUT = 10      # watch.py emit is fire-and-forget


# ---------------------------------------------------------------- tiny io helpers

def out(line=""):
    print(line, flush=True)


def read_text(path, default=""):
    try:
        with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


def rel(d, path):
    """A run-dir-relative slash-path: safe to print, safe to store, safe to grep."""
    n = os.path.normpath(os.path.abspath(path)).replace(os.sep, "/")
    base = os.path.normpath(os.path.abspath(d)).replace(os.sep, "/")
    if n.lower().startswith(base.lower() + "/"):
        return n[len(base) + 1:]
    return n


def quote(arg):
    """Shell-quote one token for the printed COMMAND= line (no shlex: not in the import budget)."""
    if os.name == "nt":
        esc = str(arg).replace('"', '\\"')
        return '"' + esc + '"' if re.search(r"[\s\"&|<>^]", str(arg)) else str(arg)
    text = str(arg)
    if text and not re.search(r"[^A-Za-z0-9_@%+=:,./-]", text):
        return text
    return "'" + text.replace("'", "'\"'\"'") + "'"


def load_state(d):
    """Read run.json defensively: fan.py rewrites it on every change, a read can land mid-write."""
    for _i in range(5):
        try:
            with io.open(os.path.join(d, "run.json"), "r", encoding="utf-8") as fh:
                return json.load(fh)
        except ValueError:
            time.sleep(0.05)
        except OSError:
            return None
    return None


def patch_state(d, tid, **kv):
    """Add host metadata keys to one task, keeping every other byte of run.json.

    `status`, `session`, `digest` and `owns` belong to the engine; asking to write one is
    a bug, so it is refused rather than silently applied.
    """
    st = load_state(d)
    if st is None:
        return False
    for t in st.get("tasks", []):
        if t.get("id", "").lower() == tid.lower():
            for key, val in kv.items():
                if key in GUARD:
                    out("ERROR kind=self-check msg=refused to write engine field %s" % key)
                    return False
                if key not in KEYS:
                    out("ERROR kind=self-check msg=unknown host field %s" % key)
                    return False
                t[key] = val
            payload = json.dumps(st, indent=1, ensure_ascii=False)
            tmp = os.path.join(d, "run.json.hosts.tmp")
            with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
            os.replace(tmp, os.path.join(d, "run.json"))
            return True
    return False


# ---------------------------------------------------------------- run / task lookup

def find_root(given):
    if given:
        return os.path.abspath(given)
    cur = os.getcwd()
    while True:
        if os.path.isdir(os.path.join(cur, ".fanout")):
            return cur
        up = os.path.dirname(cur)
        if up == cur:
            return os.getcwd()
        cur = up


def open_run(a):
    """Return (root, run, dir, state) or exit 3. Never a traceback, always a grep-able line."""
    root = find_root(getattr(a, "root", ""))
    base = os.path.join(root, ".fanout")
    if not os.path.isdir(base):
        out('ERROR kind=no-run msg=no .fanout under %s' % root.replace(os.sep, "/"))
        out("NEXT: python -I \"$SKILL_DIR/scripts/fan.py\" init --root <project-dir>")
        sys.exit(E_NORUN)
    run = getattr(a, "run", "") or "latest"
    if run == "latest":
        run = read_text(os.path.join(base, "latest")).strip()
        if not run:
            cands = sorted(x for x in os.listdir(base) if os.path.isdir(os.path.join(base, x)))
            run = cands[-1] if cands else ""
    d = os.path.join(base, run) if run else ""
    if not run or not os.path.isdir(d):
        out("ERROR kind=no-run msg=no run %s under %s" % (run or "?", base.replace(os.sep, "/")))
        out("NEXT: python -I \"$SKILL_DIR/scripts/fan.py\" runs --root %s" % root.replace(os.sep, "/"))
        sys.exit(E_NORUN)
    st = load_state(d)
    if st is None:
        out("ERROR kind=no-run msg=run.json missing or unreadable in %s" % rel(root, d))
        sys.exit(E_NORUN)
    st.setdefault("tasks", [])
    return root, run, d, st


def find_task(st, tid, a):
    for t in st.get("tasks", []):
        if t.get("id", "").lower() == str(tid).lower():
            return t
    ids = ",".join(t.get("id", "?") for t in st.get("tasks", [])) or "none"
    out("ERROR kind=no-task task=%s msg=this run has %s" % (tid, ids))
    sys.exit(E_NORUN)


def need_task(a):
    root, run, d, st = open_run(a)
    if not getattr(a, "task", ""):
        out("ERROR kind=no-task msg=--task is required")
        sys.exit(E_NORUN)
    t = find_task(st, a.task, a)
    return root, run, d, st, t


# ---------------------------------------------------------------- engine + board calls

def engine(args, root, run, echo=False):
    """Call fan.py as a subprocess with this interpreter. Returns (rc, stdout_text)."""
    argv = [PY, "-I", FAN] + list(args) + ["--root", root, "--run", run]
    try:
        p = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=1800,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError) as exc:
        out("ERROR kind=engine cmd=%s msg=%s" % (args[0] if args else "?", exc))
        return 1, ""
    text = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
    if echo:
        for line in text.rstrip("\n").splitlines():
            out(line)
    if p.returncode:
        low = text.lower()
        if "no such task" in low or "run.json" in low or "no .fanout" in low or "run not found" in low:
            sys.exit(E_NORUN)
        sys.exit(E_ASSERT)
    return p.returncode, text


def board(root, run, tid, kind, text):
    """One line on the orchestrator's board. Display-only: it cannot approve or close anything.

    Kinds come from watch.py's own list (note, ack, turn, attention, question, blocker,
    report, verify, shell) - `watch.py check` fails a run that invents one.
    """
    argv = [PY, "-I", WATCH, "emit", "--root", root, "--run", run,
            "--task", tid, "--kind", kind, "--text", text]
    try:
        p = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=BOARD_TIMEOUT,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return p.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


# ---------------------------------------------------------------- host table

def flag(name, required=False, note="", aliases=None, opt=""):
    """One CLI flag a host *claims* to have. `opt` is the launch option that supplies its value."""
    return {"name": name, "aliases": aliases or [name], "required": required,
            "note": note, "opt": opt, "bool": not opt}


"""Where each host keeps its session id inside the JSON result object (per-host key order).

Claude Code writes `session_id`; the Grok/Cursor CLI writes `sessionId`; the Qoder CLI is only
documented as emitting json, so `reap` tries both spellings plus a generic scan. A host that
renames its key degrades to "no-json-result", never to a wrong id."""
SESSION_CLAUDE = ("session_id", "sessionId")
SESSION_CURSOR = ("sessionId", "session_id")
SESSION_QODER = ("session_id", "sessionId", "chatId", "conversationId")
# Last resort when a host is not in the table: any of these, in this order.
SESSION_ANY = ("session_id", "sessionId", "sessionKey", "chatId", "conversationId", "id")


CLAUDE_REF = "vendor page code.claude.com/docs/en/cli-reference + /en/headless (read 2026-12-29)"
GROK_REF = ("vendor CLI docs under the Grok Build brand, collected in references/host-facts.md "
            "(docs.grok.com/build/cli/headless-scripting); the cursor.com CLI pages 308 into that "
            "tree, so every flag below is unverified until this script's own `--help` probe proves it")
LEGACY_CURSOR = ("legacy Cursor CLI spellings: third-party write-ups only (forum.cursor.com, "
                 "developersdigest.tech/reference/cursor-cli), absent from any reachable "
                 "first-party page - unverified, optional-only")
QODER_REF = "vendor page docs.qoder.com/cli/cli-reference, as recorded in references/host-facts.md"


def emit(have, name):
    """The spelling this binary's own --help printed (long form preferred), or '' if it never showed."""
    return (have or {}).get(name, "")


def argv_cli(prompt_file, opts):
    """Shared headless argv builder for every CLI host.

    The prompt is never here: it rides on stdin (fan.py owns the bytes). `opts["head"]` holds the
    required non-interactive spellings - `launch` only gets this far after `verify` proved them -
    while every other flag is emitted in the exact spelling the runtime probe saw, and dropped with
    a note when `--help` did not show it. A wrong guess degrades the run, it cannot break it.
    """
    have, argv = opts.get("have") or {}, [opts["bin"]]
    # --force asks for the host's blanket approval flag; where one exists it supersedes the narrow
    # permission options, so they are not emitted alongside it and the child gets one story, not two.
    skip = set(opts.get("superseded", ())) if opts.get("force") else set()
    argv += [h for h in opts.get("head", ()) if not h.startswith("--") or emit(have, h)]
    for name, key in opts.get("bools", ()):
        if opts.get(key):
            spell = emit(have, name)
            if spell:
                argv.append(spell)
            else:
                opts.setdefault("dropped", []).append(name)
    for name, key in opts.get("pairs", ()):
        val = opts.get(key)
        if val is None or val == "" or key in skip:
            continue
        spell = emit(have, name)
        if spell:
            argv += [spell, str(val)]
        else:
            opts.setdefault("dropped", []).append(name)
    return argv


CLAUDE_PAIRS = (("--output-format", "output_format"), ("--permission-mode", "permission_mode"),
                ("--permission-prompts", "permission_prompts"), ("--allowedTools", "allowed_tools"),
                ("--model", "model"), ("--add-dir", "add_dir"), ("--max-turns", "max_turns"),
                ("--resume", "resume"))
QODERCLI_PAIRS = (("--output-format", "output_format"), ("--permission-mode", "permission_mode"),
                  ("--allowed-tools", "allowed_tools"), ("--disallowed-tools", "disallowed_tools"),
                  ("--model", "model"), ("--add-dir", "add_dir"), ("--max-turns", "max_turns"),
                  ("--session-id", "session_id"), ("--resume", "resume"), ("-w", "cwd"))
QODERCLI_BOOLS = (("--dangerously-skip-permissions", "force"),)
CURSOR_PAIRS = (("--output-format", "output_format"), ("-r", "resume"), ("-s", "session_id"),
                ("--model", "model"), ("--max-turns", "max_turns"), ("--allow", "allow"),
                ("--deny", "deny"), ("--cwd", "cwd"))
CURSOR_BOOLS = (("--always-approve", "force"), ("-c", "cont"), ("--force", "force_legacy"),
                ("--approve-mcps", "approve_mcps"), ("--stream-partial-output", "partial"))


def argv_claude(prompt_file, opts):
    opts.setdefault("head", ["-p"])
    opts.setdefault("pairs", CLAUDE_PAIRS)
    return argv_cli(prompt_file, opts)


def argv_qodercli(prompt_file, opts):
    opts.setdefault("head", ["-p"])
    opts.setdefault("pairs", QODERCLI_PAIRS)
    opts.setdefault("bools", QODERCLI_BOOLS)
    opts.setdefault("superseded", ("permission_mode", "allowed_tools", "disallowed_tools"))
    return argv_cli(prompt_file, opts)


def argv_cursor(prompt_file, opts):
    opts.setdefault("head", ["-p"])
    opts.setdefault("pairs", CURSOR_PAIRS)
    opts.setdefault("bools", CURSOR_BOOLS)
    return argv_cli(prompt_file, opts)


def argv_shim(prompt_file, opts):
    """Test double of a CLI host: `-p` plus whatever its --help happened to advertise."""
    opts.setdefault("head", ["-p"])
    opts.setdefault("pairs", (("--output-format", "output_format"), ("--resume", "resume")))
    return argv_cli(prompt_file, opts)


HOSTS = {
    "qoder": {
        "kind": "mcp", "bin": [], "flags": [], "argv": None, "defaults": {}, "session_keys": [],
        "note": "the agent makes the create_chat_session call; this script prints its args and "
                "starts nothing. Set FANOUT_QODER_MCP=1 to declare the MCP tools are really there.",
    },
    "qodercli": {
        "kind": "cli", "bin": ["qoder"], "argv": argv_qodercli, "session_keys": SESSION_QODER,
        "defaults": {"output_format": "json", "permission_mode": "accept_edits",
                     "allowed_tools": "Read,Edit,Write,Glob,Grep,Bash"},
        "note": "second, host-neutral Qoder surface: the documented CLI, same loop, no MCP tools. "
                "This is the one CLI host that was installed while writing this file, so its flags "
                "are runtime-probed here, not only cited from docs.",
        "flags": [
            flag("--print", True, "-p: non-interactive mode; passing a prompt or --print switches "
                 "to it. " + QODER_REF, aliases=["-p", "--print"]),
            flag("--output-format", note="text|json|stream-json; -o, and json carries the session "
                 "id. " + QODER_REF, opt="output_format", aliases=["-o", "--output-format"]),
            flag("--resume", note="-r [id] continues a stored session. " + QODER_REF, opt="resume",
                 aliases=["-r", "--resume"]),
            flag("--session-id", note="pin the id so a follow-up turn can find it. " + QODER_REF,
                 opt="session_id"),
            flag("--allowed-tools", note="tools that run without a prompt nobody can answer "
                 "(--disallowed-tools denies). " + QODER_REF, opt="allowed_tools"),
            flag("--disallowed-tools", note="tools to deny outright; scoped instead of blanket. "
                 "Observed in `qoder --help` on this box, absent from the docs page.",
                 opt="disallowed_tools"),
            flag("--permission-mode", note="default | accept_edits | bypass_permissions | dont_ask "
                 "| auto - the choices --help prints, so the value is not guessed. " + QODER_REF,
                 opt="permission_mode"),
            flag("--dangerously-skip-permissions", note="bypasses every permission check; only "
                 "emitted when the operator passes --force, and then --permission-mode and "
                 "--allowed-tools are dropped so the child reads one instruction. Observed in "
                 "`qoder --help`.", opt="force"),
            flag("-w", note="--cwd <dir> sets the child's working directory. Observed in "
                 "`qoder --help` as `-w, --cwd`.", opt="cwd", aliases=["-w", "--cwd"]),
            flag("--model", note="model name; --list-models enumerates. " + QODER_REF, opt="model"),
            flag("--max-turns", note=QODER_REF + "; NOT advertised by `qoder --help` on this box, "
                 "so the probe drops it and the run is simply uncapped", opt="max_turns"),
            flag("--add-dir", note="extra working directory. " + QODER_REF, opt="add_dir"),
        ],
    },
    "claude": {
        "kind": "cli", "bin": ["claude"], "argv": argv_claude, "session_keys": SESSION_CLAUDE,
        "defaults": {"output_format": "json", "permission_mode": "acceptEdits",
                     "permission_prompts": "none",
                     "allowed_tools": "Read,Edit,Write,MultiEdit,Glob,Grep,Bash"},
        "note": "headless `claude -p` reading the prompt on stdin.",
        "flags": [
            flag("--print", True, "-p: run one turn non-interactively and exit. " + CLAUDE_REF,
                 aliases=["-p", "--print"]),
            flag("--output-format", note="json adds session_id/is_error/subtype/total_cost_usd. "
                 + CLAUDE_REF, opt="output_format"),
            flag("--permission-mode", note="acceptEdits writes files unattended; dontAsk denies "
                 "anything that would prompt. " + CLAUDE_REF, opt="permission_mode"),
            flag("--permission-prompts", note="`none`: nobody can answer, so Claude Code denies "
                 "instead of hanging an orphaned child (v2.1.259+). " + CLAUDE_REF,
                 opt="permission_prompts"),
            flag("--allowedTools", note="comma list that runs without asking (alias "
                 "--allowed-tools). " + CLAUDE_REF, opt="allowed_tools",
                 aliases=["--allowedTools", "--allowed-tools"]),
            flag("--resume", note="follow-up turn on a stored session id or transcript path. "
                 + CLAUDE_REF, opt="resume"),
            flag("--model", note="model alias or full id. " + CLAUDE_REF, opt="model"),
            flag("--add-dir", note="extra writable directory. " + CLAUDE_REF, opt="add_dir"),
            flag("--max-turns", note="cap the agentic turns (print mode only, unbounded by "
                 "default). " + CLAUDE_REF, opt="max_turns"),
        ],
    },
    "cursor": {
        "kind": "cli", "bin": ["grok", "agent", "cursor-agent"], "argv": argv_cursor,
        "defaults": {"output_format": "json"},
        "session_keys": SESSION_CURSOR,
        "note": "the Cursor CLI surface, whose current documented binary is `grok`; detect probes "
                "grok, then agent, then the legacy cursor-agent name.",
        "flags": [
            flag("-p", True, "headless print mode (`grok -p \"...\"`). " + GROK_REF,
                 aliases=["-p", "--single"]),
            flag("--output-format", note="json | streaming-json | text. " + GROK_REF,
                 opt="output_format"),
            flag("-r", note="continue a stored chat by id (--resume). " + GROK_REF, opt="resume",
                 aliases=["-r", "--resume"]),
            flag("-c", note="continue the most recent chat. " + GROK_REF, opt="cont",
                 aliases=["-c", "--continue"]),
            flag("-s", note="pin/choose the session id (--session-id). " + GROK_REF,
                 opt="session_id", aliases=["-s", "--session-id"]),
            flag("--always-approve", note="auto-approve every tool call (alias --yolo) - this is "
                 "the documented unattended story. " + GROK_REF, opt="force",
                 aliases=["--always-approve", "--yolo"]),
            flag("--allow", note="scoped permission rule instead of blanket approval. " + GROK_REF,
                 opt="allow"),
            flag("--deny", note="scoped denial; deny beats allow. " + GROK_REF, opt="deny"),
            flag("--model", note="model name. " + GROK_REF, opt="model"),
            flag("--max-turns", note="cap the agentic turns. " + GROK_REF, opt="max_turns"),
            flag("--cwd", note="run the child from another directory. " + GROK_REF, opt="cwd"),
            flag("--force", note=LEGACY_CURSOR + "; optional-only, never emitted unless --help "
                 "shows it", opt="force_legacy"),
            flag("--approve-mcps", note=LEGACY_CURSOR + "; optional-only", opt="approve_mcps"),
            flag("--stream-partial-output", note=LEGACY_CURSOR + "; optional-only", opt="partial"),
        ],
    },
    "mock": {
        "kind": "test", "bin": [], "flags": [], "argv": None, "defaults": {},
        "session_keys": SESSION_CLAUDE,
        "note": "test double: a generated Python worker that writes a real handoff. Proves the "
                "plumbing on a box with no agent CLI. Not a real agent - it does no work.",
    },
    # ---- selftest fixtures (not hosts; `detect` never lists them) ----
    "absent": {
        "kind": "cli", "bin": ["fanout-host-that-is-not-installed"], "flags": [],
        "argv": argv_claude, "defaults": {}, "session_keys": SESSION_CLAUDE,
        "note": "fixture for the exit-2 path: a CLI host whose binary cannot exist.",
    },
    "shim": {
        "kind": "cli", "bin": [], "session_keys": SESSION_CLAUDE,
        "flags": [
            flag("--print", True, "shim fixture: required headless flag",
                 aliases=["-p", "--print"]),
            flag("--resume", note="shim fixture: optional resume flag", opt="resume"),
        ],
        "argv": argv_shim, "defaults": {"output_format": "json"},
        "note": "fixture for the runtime flag probe: point FANOUT_BIN_SHIM at a script whose "
                "--help text does or does not name the flags.",
    },
}


def host_name(name):
    key = (name or "").strip().lower()
    if key not in HOSTS:
        out("ERROR kind=bad-host host=%s known=%s" % (name, ",".join(ORDER)))
        sys.exit(E_ASSERT)
    return key


def bin_path(host):
    """Absolute path to a host binary, honouring a FANOUT_BIN_<HOST> override, else ''."""
    spec = HOSTS[host]
    env = os.environ.get("FANOUT_BIN_" + host.upper())
    if env:
        return env if os.path.isfile(env) or shutil.which(env) else ""
    cands = list(spec["bin"])
    if host == "mock":
        cands = [PY]
    for cand in cands:
        got = shutil.which(cand)
        if got:
            return got
    return ""


def invoke(binp):
    """How to actually run a probe target. A `.py` shim goes through this interpreter."""
    return [PY, "-I", binp] if binp.lower().endswith((".py", ".js")) else [binp]


def probe_help(binp):
    """(help_text, ok). 5 s cap, stdin from nowhere, no network - a hung CLI cannot wedge us."""
    try:
        p = subprocess.run(invoke(binp) + ["--help"], capture_output=True, text=True,
                           timeout=HELP_TIMEOUT, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace")
        return ((p.stdout or "") + "\n" + (p.stderr or "")).strip(), True
    except subprocess.TimeoutExpired:
        return "", False
    except OSError:
        return "", False


def flag_in_help(text, f):
    """The alias this binary actually printed for flag `f`, or "" when the help text never named it.

    Returning the spelling instead of a bool is what stops us emitting a flag the docs claim in a
    form this version rejects: the long form wins when both are advertised, a bare `-p` is used when
    only the short one is.
    """
    for alias in f["aliases"]:
        # Help text packs flags as `[-p|--print]`, `(--resume id)`, `--model <model>`, so the
        # boundary is any punctuation around the token, not just a space.
        if re.search(r"(^|[\s,'\"=\[(|])%s([\s,=:'\"\])|]|$)" % re.escape(alias), text, re.M):
            return alias
    return ""


# ---------------------------------------------------------------- probing + cache

def cache_path(d):
    return os.path.join(d, CACHE)


def bin_stamp(binp):
    """Size+mtime of the binary, as one cheap string - no subprocess, no network.

    A cached verdict is only valid for the exact file that was probed. `claude` updating itself
    mid-run, or someone repointing FANOUT_BIN_* at a wrapper, changes this stamp, and the next
    probe re-reads the real `--help` instead of trusting the stale answer.
    """
    try:
        st = os.stat(binp)
        return "%d:%d" % (int(st.st_mtime), st.st_size)
    except OSError:
        return "?"


def probe(host):
    """Runtime truth about one host's flags: {bin, kind, help_ok, flags{name: bool}, aliases{name: str}}.

    Nothing is emitted and nothing is assumed from the docs: a flag counts only if the
    binary's own `--help` text names it, and the string stored is the spelling it used.
    """
    spec = HOSTS[host]
    rec = {"host": host, "kind": spec["kind"], "bin": "", "help_ok": True, "flags": {},
           "aliases": {}, "stamp": ""}
    if spec["kind"] in ("mcp", "test") or not spec["flags"]:
        rec["bin"] = PY if spec["kind"] == "test" else bin_path(host)
        return rec
    binp = bin_path(host)
    rec["bin"] = binp
    rec["stamp"] = bin_stamp(binp)
    if not binp:
        for f in spec["flags"]:
            rec["flags"][f["name"]] = False
        rec["help_ok"] = False
        return rec
    text, ok = probe_help(binp)
    rec["help_ok"] = ok
    for f in spec["flags"]:
        seen = flag_in_help(text, f) if (ok and text) else ""
        rec["flags"][f["name"]] = bool(seen)
        if seen:
            rec["aliases"][f["name"]] = seen
    return rec


def get_probe(root, run, d, host, refresh=False):
    """Cached per run so `launch --all-ready` probes the binary once. No run dir, no cache."""
    if not d or not os.path.isdir(d):
        return probe(host)
    data = None
    cp = cache_path(d)
    if os.path.isfile(cp):
        try:
            with io.open(cp, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (ValueError, OSError):
            data = None
    data = data if isinstance(data, dict) else {}
    cur = data.get(host)
    want = bin_path(host)
    if not refresh and isinstance(cur, dict) and cur.get("bin") == want and             cur.get("stamp", "?") == bin_stamp(want):
        return cur
    rec = probe(host)
    rec["ts"] = int(time.time())
    data[host] = rec
    try:
        tmp = cp + ".tmp"
        with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, cp)
    except OSError:
        out("WARN cache=unwritable path=%s" % rel(root, cp))
    return rec


def verified_flags(rec, host):
    """canonical flag name -> the spelling this binary's --help really printed, proven ones only."""
    spec = HOSTS[host]
    flags, aliases = rec.get("flags") or {}, rec.get("aliases") or {}
    have = {}
    for f in spec["flags"]:
        if flags.get(f["name"]):
            have[f["name"]] = aliases.get(f["name"]) or f["aliases"][0]
    return have


def resume_flag(host, rec):
    """The verified spelling of this host's 'continue this session' flag, or "" if unproven.

    The canonical name differs per host (`--resume` on Claude Code and the shim, `-r` on the
    Grok/Cursor CLI and the Qoder CLI), so chase asks the table which flag feeds its `resume`
    option and then asks the probe whether that binary really has it.
    """
    have = verified_flags(rec or {}, host)
    for f in (HOSTS.get(host) or {}).get("flags") or ():
        if f["opt"] == "resume":
            return have.get(f["name"], "")
    return ""


def try_run(a):
    """(root, run, d) with d == '' when there is no run yet - verify/detect do not need one."""
    root = find_root(getattr(a, "root", ""))
    base = os.path.join(root, ".fanout")
    run = getattr(a, "run", "") or "latest"
    if run == "latest":
        run = read_text(os.path.join(base, "latest")).strip()
    d = os.path.join(base, run) if run else ""
    return root, run, (d if os.path.isdir(d) else "")


def cmd_verify(a):
    host = host_name(a.host)
    root, run, d = try_run(a)
    if not d:
        out("ERROR kind=no-run msg=verify caches its verdict in %s -- pass --run, or fan.py init first"
            % CACHE)
        sys.exit(E_NORUN)
    rec = get_probe(root, run, d, host, refresh=a.refresh)
    spec = HOSTS[host]
    out("HOST %s bin=%s kind=%s ready=%s note=probe-of-record" % (
        host, rec.get("bin") or "absent", spec["kind"], "yes" if rec.get("bin") else "no"))
    if not rec.get("bin") and spec["kind"] == "cli":
        out("NOTE host=%s candidates=%s hint=install-it-or-use---host-mock" % (
            host, ",".join(spec["bin"])))
        out("VERIFY host=%s pass=0 fail=0 bin=absent" % host)
        sys.exit(E_NOBIN)
    if not rec.get("help_ok") and spec["flags"]:
        out("NOTE host=%s help-probe=failed-or-timed-out treat=all-flags-missing" % host)
    npass = nfail = 0
    for f in spec["flags"]:
        seen = (rec.get("flags") or {}).get(f["name"])
        if seen:
            npass += 1
            spell = (rec.get("aliases") or {}).get(f["name"], f["name"])
            # `as=` only appears when the binary spells it differently from the table's canonical
            # name, which is the whole point of the probe: it reports what it saw, not what docs say.
            out("FLAG %s ok%s" % (f["name"], "" if spell == f["name"] else " as=%s" % spell))
        elif f["required"]:
            nfail += 1
            out("FLAG %s MISSING" % f["name"])
        else:
            out("FLAG %s MISSING(optional)" % f["name"])
    if spec["flags"]:
        out("NOTE help=%s cache=%s" % ("probed-at-runtime" if rec.get("help_ok") else "unreadable",
                                      rel(root, cache_path(d)) if d else "no-run-dir"))
    out("VERIFY host=%s pass=%d fail=%d" % (host, npass, nfail))
    sys.exit(E_ASSERT if nfail else E_OK)


def cmd_detect(a):
    out("NOTE box=%s python=%s" % (platform.system().lower(), platform.python_version()))
    for host in ORDER:
        spec = HOSTS[host]
        if spec["kind"] == "mcp":
            declared = os.environ.get("FANOUT_QODER_MCP", "") == "1"
            out("HOST %s bin=absent kind=mcp ready=%s note=%s" % (
                host, "yes" if declared else "no",
                "agent-side-mcp-declared" if declared else "set-FANOUT_QODER_MCP=1-when-the-"
                "agent-really-has-create_chat_session"))
            continue
        if spec["kind"] == "test":
            out("HOST %s bin=%s kind=test ready=%s note=test-double-not-an-agent" % (
                host, PY, "yes" if os.path.exists(PY) else "no"))
            continue
        binp = bin_path(host)
        out("HOST %s bin=%s kind=cli ready=%s note=%s" % (
            host, binp or "absent", "yes" if binp else "no",
            "flags-unprobed-run-verify" if binp else "not-on-PATH"))
    out("NOTE ready=means-the-binary-was-found; run `verify --host X` before trusting its flags")
    sys.exit(E_OK)


def pick_host(want, root, run, d):
    want = (want or "auto").strip().lower()
    if want != "auto":
        host_name(want)
        return want
    for host in ORDER:
        spec = HOSTS[host]
        if spec["kind"] == "mcp" and os.environ.get("FANOUT_QODER_MCP", "") != "1":
            continue
        if spec["kind"] == "test":
            return host
        if bin_path(host):
            return host
    return "mock"


# ---------------------------------------------------------------- child plumbing

def ensure_dirs(d):
    for sub in ("prompts", "logs", "pids", "mock"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)


def write_prompt(d, root, run, tid, suffix=""):
    """The prompt bytes come from fan.py, written to the run dir. Never re-rendered here."""
    ensure_dirs(d)
    path = os.path.join(d, "prompts", tid + suffix + ".txt")
    engine(["dispatch", "--task", tid, "--out", path], root, run)
    if not os.path.isfile(path):
        out("ERROR kind=engine cmd=dispatch msg=no prompt file for %s" % tid)
        sys.exit(E_ASSERT)
    return path


MOCK_WORKER = '''#!/usr/bin/env python3
"""Generated by hosts.py: the `{tid}` mock worker (a test double, not an agent).

It does no thinking. It reads the child prompt, finds the handoff path the prompt names,
writes a deliverable and a valid 6-field handoff under the run dir, prints one JSON result
object like a headless agent CLI would, and exits 0. That is enough to prove dispatch ->
launch -> reap -> done -> fold on a machine with no agent binary installed.
"""
import json
import os
import re
import sys
import time

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
task = "{tid}"
label = sys.argv[2] if len(sys.argv) > 2 else "launch"
exit_file = sys.argv[3] if len(sys.argv) > 3 else ""

text = ""
if prompt and os.path.isfile(prompt):
    with open(prompt, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
if not text:
    try:
        text = sys.stdin.read()
    except Exception:
        text = ""

m = re.search(r"^\\s*handoff:\\s*(\\S+)\\s*$", text, re.M)
handoff = m.group(1) if m else ""
run_dir = os.path.dirname(os.path.dirname(handoff)) if handoff else ""
want_files = "FILES:" in text
files_note = re.search(r"FILES:\\s*([^\\n]*)", text)
files_hint = (files_note.group(1).strip() if files_note else "")[:120]

# FANOUT_MOCK_DELAY holds the handoff back so a live board can be filmed while the double is still
# working (tools/make_docs_gif.py needs the card to sit in the running state). Only the launch turn
# waits, and only when the variable is set, so every selftest and demo leg keeps an immediate double.
try:
    hold = max(0.0, float(os.environ.get("FANOUT_MOCK_DELAY") or 0))
except ValueError:
    hold = 0.0
if hold and label == "launch":
    time.sleep(hold)

rc = 1
body = []
if handoff and run_dir and os.path.isdir(run_dir):
    deliv_dir = os.path.join(run_dir, "mock", "deliverables")
    os.makedirs(deliv_dir, exist_ok=True)
    deliv = os.path.join(deliv_dir, task + ".md")
    with open(deliv, "w", encoding="utf-8", newline="\\n") as fh:
        fh.write("# mock deliverable {tid}\\n\\nWritten by the test double on a %s turn.\\n" % label)
    with open(handoff, "w", encoding="utf-8", newline="\\n") as fh:
        fh.write("STATUS: done\\n")
        fh.write("SUMMARY: mock {tid} (%s turn) wrote its handoff and one deliverable\\n" % label)
        fh.write("FILES: %s\\n" % deliv.replace(os.sep, "/"))
        fh.write("VERIFY: python -I <engine> done --task {tid} => handoff parseable\\n")
        fh.write("NOTES: test double; prompt asked for: %s; FOLLOWUP: none\\n" % files_hint)
        fh.write("ANSWER: mock {tid} finished on the %s turn\\n" % label)
    body = [{"path": deliv.replace(os.sep, "/"), "bytes": os.path.getsize(deliv)}]
    rc = 0
else:
    sys.stderr.write("mock {tid}: no handoff path in the prompt (want FILES=%s)\\n" % want_files)

print(json.dumps({"type": "result", "subtype": "success" if rc == 0 else "error",
                  "is_error": rc != 0, "result": "mock {tid} %s turn done" % label,
                  "session_id": "mock-{tid}-" + str(os.getpid()),
                  "total_cost_usd": 0.0, "files": body}, ensure_ascii=False))
sys.stdout.flush()
if exit_file:
    try:
        with open(exit_file, "w", encoding="utf-8") as fh:
            fh.write(str(rc))
    except OSError:
        pass
sys.exit(rc)
'''


def write_mock(d, tid, label="launch"):
    # callers hand in either a launch label or a chase suffix, so normalise before naming the file:
    # a stray leading dot would produce mock/T01..py and a stray empty one mock/T01..py too.
    ensure_dirs(d)
    label = (label or "launch").lstrip(".")
    path = os.path.join(d, "mock", tid if label == "launch" else tid + "." + label + ".py")
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(MOCK_WORKER.replace("{tid}", tid))
    return path


def spawn(argv, cwd, stdin_path, out_path, err_path):
    """Detached child, no console, no pipe to fill. Returns the pid, or '' on failure."""
    ensure_parent(out_path)
    sin = sout = serr = None
    try:
        sin = io.open(stdin_path, "rb") if stdin_path else subprocess.DEVNULL
        sout = io.open(out_path, "wb")
        serr = io.open(err_path, "ab")
        kw = {"cwd": cwd, "stdin": sin, "stdout": sout, "stderr": serr, "shell": False}
        if os.name == "nt":
            kw["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        proc = subprocess.Popen(argv, **kw)
        return proc.pid
    except OSError as exc:
        out("ERROR kind=spawn msg=%s argv0=%s" % (exc, argv[0] if argv else "?"))
        return ""
    finally:
        for fh in (sin, sout, serr):
            if fh not in (None, subprocess.DEVNULL):
                try:
                    fh.close()
                except OSError:
                    pass


def ensure_parent(path):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)


def pid_alive(pid):
    """True / False / None (this box cannot tell). No psutil, no ctypes, no tasklist."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return False
    if os.name == "nt":
        return windows_alive(pid)
    if os.path.isdir("/proc"):
        if not os.path.isdir("/proc/%d" % pid):
            return False
        # A child that exited and has not been reaped by its parent stays in /proc as a zombie.
        # Windows has no such state, so the same code reads a dead worker as running on Linux --
        # and `stop` then escalates SIGINT/SIGTERM/SIGKILL against a process that is already gone.
        try:
            raw = io.open("/proc/%d/stat" % pid, "rb").read().decode("utf-8", "replace")
            close = raw.rindex(")")          # comm may hold spaces and parens; state follows the last one
            state = raw[close + 2:close + 3]
        except (OSError, ValueError):
            return True
        return state != "Z"
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True          # it exists, it just isn't ours to signal
    except OSError:
        return False
    return True


_PS_STATE = []


def windows_alive(pid):
    """Get-Process is the only liveness probe left once ctypes and tasklist are off the table."""
    if _PS_STATE and _PS_STATE[0] == "no":
        return None
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "if (Get-Process -Id %d -ErrorAction SilentlyContinue) { 'alive' }" % pid],
                           capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError):
        _PS_STATE[:] = ["no"]
        return None
    return "alive" in (p.stdout or "")


def first_of(obj, *keys):
    """First present key out of several spellings - camelCase hosts included."""
    for k in keys:
        if isinstance(obj, dict) and obj.get(k) not in (None, "", []):
            return obj.get(k)
    return None


def read_session(obj, host=""):
    """(session_id, key_that_matched) out of a host's final JSON object.

    The id lives under a different name per host: Claude Code writes `session_id`, the Grok/Cursor
    CLI writes `sessionId`, and the docs for the Qoder CLI only promise json output without naming
    the field. So the host's own key list from the table is tried first, then every known spelling,
    then one level of nesting. No match returns ("", "none") - the caller prints `no-json-result`
    or keeps the `host:pid` handle rather than inventing an id.
    """
    if not isinstance(obj, dict):
        return "", "none"
    keys = [k for k in ((HOSTS.get(host) or {}).get("session_keys") or []) if k]
    for k in SESSION_ANY:
        if k not in keys:
            keys.append(k)
    for k in keys:
        val = obj.get(k)
        if isinstance(val, str) and val.strip():
            return val.strip(), k
        if isinstance(val, dict):
            inner, _k = read_session(val, host)
            if inner:
                return inner, k + "." + _k
    # Nothing matched by name: one pass over nested objects, still reading only known key names.
    for k, val in obj.items():
        if isinstance(val, dict):
            inner, _k = read_session(val, host)
            if inner:
                return inner, k + "." + _k
    return "", "none"


def last_json(text):
    """The last balanced JSON object in a child's stdout, or None. Handles pretty-printed output."""
    if not text:
        return None
    tail = text[-400000:]
    starts = [m.start() for m in re.finditer(r"\{", tail)]
    for pos in reversed(starts[-400:]):
        chunk = tail[pos:].rstrip()
        try:
            obj = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, list) and obj and isinstance(obj[-1], dict):
            return obj[-1]
    return None


def read_exit(d, tid, label=""):
    p = os.path.join(d, "pids", tid + label + ".exit")
    txt = read_text(p).strip()
    return int(txt) if re.fullmatch(r"-?\d+", txt) else None


def read_pid(d, tid, t=None, label=""):
    pid = (t or {}).get("pid")
    if pid and not label:
        return int(pid)
    txt = read_text(os.path.join(d, "pids", tid + label + ".pid")).strip()
    return int(txt) if re.fullmatch(r"\d+", txt) else None


def handoff_state(d, t):
    """(path, STATUS-field-value-or-'', bytes) - reads the one field fan.py reads."""
    relp = (t or {}).get("handoff") or os.path.join("handoff", (t or {}).get("id", "") + ".md")
    path = relp if os.path.isabs(relp) else os.path.join(d, relp.replace("\\", "/"))
    txt = read_text(path)
    m = re.search(r"^\s*STATUS\s*[:=]\s*(\S+)", txt, re.M)
    return path, (m.group(1).strip().lower() if m else ""), len(txt.encode("utf-8")) if txt else 0


def child_plan(host, d, tid, prompt, st, over, suffix="", refresh=False, dry=False):
    """Decide the argv for one child. Returns (argv, dropped_flags, bin, probe_record).

    With `dry` nothing is written: the mock script path is the one `launch` would create.
    """
    spec = HOSTS[host]
    if spec["kind"] == "mcp":
        return None, [], "", {}
    if spec["kind"] == "test":
        # name it exactly the way write_mock will, so --dry prints the file launch really creates:
        # mock/T01 for a launch turn, mock/T01.<turn>.py for a chase or a resume.
        lbl = (suffix or "launch").lstrip(".")
        script = os.path.join(d, "mock", tid if lbl == "launch" else tid + "." + lbl + ".py")
        exitf = os.path.join(d, "pids", tid + suffix + ".exit")
        if not dry:
            script = write_mock(d, tid, suffix)
        argv = [PY, "-I", script, prompt, "launch" if not suffix else suffix.lstrip("."), exitf]
        return argv, [], PY, {"host": host, "kind": "test", "bin": PY, "help_ok": True, "flags": {}}
    # `--dry` reads the binary but must not leave the cache behind, so it bypasses get_probe.
    rec = over.pop("probe", None) or (probe(host) if dry else
                                      get_probe(os.path.dirname(os.path.dirname(d)), "", d,
                                                host, refresh=refresh))
    have = verified_flags(rec, host)
    opts = dict(spec.get("defaults") or {})
    opts["bin"] = rec.get("bin") or bin_path(host)
    if st.get("model") and not over.get("model"):
        opts["model"] = st["model"]
    opts["have"] = have
    opts.update(over)
    argv = spec["argv"](prompt, opts)
    if argv and argv[0].lower().endswith((".py", ".js")):
        # A script-shaped "binary" (the selftest shim, a wrapper someone points FANOUT_BIN_* at)
        # cannot be CreateProcess'd on Windows, so it goes through this interpreter - the same
        # routing the `--help` probe uses, which is why the two paths can never disagree.
        argv = invoke(argv[0]) + argv[1:]
    return argv, opts.get("dropped", []), opts["bin"], rec


def ready_ids(root, run):
    """Tasks `fan.py next` says are dispatchable right now, read from its own output."""
    _rc, text = engine(["next", "--limit", "64"], root, run)
    ids = []
    for line in text.splitlines():
        m = re.match(r"^  ([A-Za-z0-9][A-Za-z0-9._-]*)\s", line)
        if m and "queued" not in line.split()[0]:
            ids.append(m.group(1))
    return ids


def command_line(cwd, argv, prompt, shell=None):
    """The informational COMMAND= line. `launch` itself spawns argv without any shell."""
    shell = shell or ("cmd" if os.name == "nt" else "sh")
    body = " ".join(quote(x) for x in argv) + " < " + quote(prompt)
    if shell == "cmd":
        return "cd /d " + quote(cwd) + " && " + body
    return "cd " + quote(cwd) + " && " + body


# ---------------------------------------------------------------- build / launch

def cmd_build(a):
    root, run, d, st, t = need_task(a)
    tid = t["id"]
    host = pick_host(a.host, root, run, d)
    spec = HOSTS[host]
    if a.dry:
        prompt = os.path.join(d, "prompts", tid + ".txt")
        out("PROMPT=%s note=not-written-dry" % prompt.replace(os.sep, "/"))
        out("NOTE dry=yes wrote=no state=untouched")
    else:
        prompt = write_prompt(d, root, run, tid)
        out("PROMPT=" + prompt.replace(os.sep, "/"))
        out("BYTES=%d" % os.path.getsize(prompt))
    if spec["kind"] == "mcp":
        out("TOOL mcp__builtin__create_chat_session host=%s" % host)
        out("COMMAND=none kind=mcp note=the-agent-calls-the-tool")
        out("NEXT python -I \"$SKILL_DIR/scripts/fan.py\" sent --task %s --session qoder:<sessionId>"
            % tid)
        sys.exit(E_OK)
    argv, dropped, _bin, _rec = child_plan(host, d, tid, prompt, st, {}, dry=a.dry)
    out("HOST %s kind=%s" % (host, spec["kind"]))
    out("ARGV=%s" % " ".join(quote(x) for x in (argv or [])))
    out("COMMAND=" + command_line(st.get("root") or root, argv or [], prompt))
    if dropped:
        out("NOTE host=%s dropped=%s reason=flag-not-in-runtime-help" % (host, ",".join(dropped)))
    out("PROMPT-TRANSPORT=stdin note=prompt never passed as argv")
    sys.exit(E_OK)


def qoder_launch(root, run, d, st, t):
    """The Qoder path starts nothing: it prints the tool call the agent has to make."""
    tid = t["id"]
    prompt = write_prompt(d, root, run, tid)
    _rc, text = engine(["dispatch", "--task", tid], root, run)
    block = text.split("---- tool call ----")[-1].strip()
    try:
        args = json.loads(block)
    except ValueError:
        args = {"tool": "mcp__builtin__create_chat_session", "arguments": {}}
    call = args.get("tool", "mcp__builtin__create_chat_session")
    cargs = args.get("arguments") or {}
    cargs["prompt"] = "<paste the verbatim contents of %s>" % prompt.replace(os.sep, "/")
    out("PROMPT=" + prompt.replace(os.sep, "/"))
    out("TOOL %s" % call)
    out("ARGS " + json.dumps(cargs, ensure_ascii=False))
    out("NOTE qoder kind=mcp note=this script cannot call the tool; the agent does, then records it")
    out("NEXT python -I \"$SKILL_DIR/scripts/fan.py\" sent --task %s --session qoder:<sessionId>" % tid)
    out("LAUNCH %s pid=none host=qoder kind=mcp log=none" % tid)
    board(root, run, tid, "note", "qoder path: tool call printed for the agent, no child started")
    return E_OK


def one_launch(root, run, d, st, t, host, a, suffix="", stdin_prompt=None, extra_note="",
               resume=""):
    spec = HOSTS[host]
    tid = t["id"]
    if spec["kind"] == "mcp":
        if a.dry:
            out("LAUNCH %s pid=dry host=qoder kind=mcp log=none" % tid)
            out("TOOL mcp__builtin__create_chat_session")
            out("NOTE dry=yes wrote=no state=untouched")
            return E_OK
        return qoder_launch(root, run, d, st, t)
    binp = bin_path(host) if spec["kind"] == "cli" else PY
    if spec["kind"] == "cli" and not binp:
        out("LAUNCH %s refused host=%s bin=absent candidates=%s" % (tid, host, ",".join(spec["bin"])))
        out("NEXT install %s, or: launch --task %s --host mock" % (spec["bin"][0], tid))
        if a.dry:
            # nothing was written and nothing will be, whatever the exit code says about the binary
            out("NOTE dry=yes wrote=no state=untouched")
        else:
            board(root, run, tid, "blocker", "host %s is not installed on this box" % host)
        return E_NOBIN
    rec = (probe(host) if a.dry else get_probe(root, run, d, host)) if spec["kind"] == "cli" else {}
    have = verified_flags(rec, host) if rec else {}
    missing = [f["name"] for f in spec["flags"] if f["required"] and not (rec.get("flags") or {}).get(f["name"])]
    if missing and not a.allow_unverified:
        out("LAUNCH %s refused host=%s flag=%s note=required-flag-not-in-runtime-help" % (
            tid, host, ",".join(missing)))
        out("NEXT re-probe with: verify --host %s --refresh, or accept the risk with --allow-unverified"
            % host)
        if a.dry:
            out("NOTE dry=yes wrote=no state=untouched")
        else:
            board(root, run, tid, "blocker", "%s refuses: %s unverified" % (host, ",".join(missing)))
        return E_ASSERT
    if a.dry:
        # --dry names the prompt it *would* write and stops there: no dispatch, no file, no state.
        prompt = os.path.join(d, "prompts", tid + suffix + ".txt")
    else:
        prompt = stdin_prompt or write_prompt(d, root, run, tid, suffix)
    over = {"have": have, "probe": rec} if rec else {"probe": rec}
    if getattr(a, "model", ""):
        over["model"] = a.model
    if getattr(a, "force", False):
        over["force"] = True
    if resume:
        over["resume"] = resume      # emitted as the spelling this binary advertised, or dropped
    argv, dropped, _b, _r = child_plan(host, d, tid, prompt, st, over, suffix=suffix, dry=a.dry)
    logf = os.path.join(d, "logs", tid + suffix + ".out.jsonl")
    errf = os.path.join(d, "logs", tid + suffix + ".err.txt")
    pidf = os.path.join(d, "pids", tid + suffix + ".pid")
    if a.dry:
        out("LAUNCH %s pid=dry host=%s log=%s" % (tid, host, rel(root, logf)))
        out("ARGV=%s" % " ".join(quote(x) for x in argv))
        out("COMMAND=" + command_line(st.get("root") or root, argv, prompt))
        out("NOTE dry=yes wrote=no state=untouched")
        return E_OK
    pid = spawn(argv, st.get("root") or root, prompt, logf, errf)
    if not pid:
        board(root, run, tid, "blocker", "spawn failed on host %s" % host)
        return E_ASSERT
    with io.open(pidf, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("%d\n" % pid)
    patch_state(d, tid, host=host, pid=pid, hostSession="%s:%d" % (host, pid), log=rel(d, logf))
    engine(["sent", "--task", tid, "--session", "%s:%d" % (host, pid)], root, run)
    label = "relaunched" if suffix else "launched"
    out("LAUNCH %s pid=%d host=%s kind=%s log=%s prompt=%s" % (
        tid, pid, host, spec["kind"], rel(d, logf), rel(d, prompt)))
    if dropped:
        out("NOTE host=%s dropped=%s reason=flag-not-in-runtime-help" % (host, ",".join(dropped)))
        board(root, run, tid, "note", "%s dropped unverified flag(s): %s" % (host, ",".join(dropped)))
    if extra_note:
        out("NOTE " + extra_note)
    board(root, run, tid, "turn", "%s %s child pid=%d on %s" % (label, tid, pid, host))
    out("FOLLOW python -I \"$SKILL_DIR/scripts/hosts.py\" reap --task %s --root %s" % (tid, root))
    return E_OK


def cmd_launch(a):
    root, run, d, st = open_run(a)
    host = pick_host(a.host, root, run, d)
    if a.all_ready:
        ids = ready_ids(root, run)
        if not ids:
            out("NONE READY host=%s" % host)
            sys.exit(E_OK)
    else:
        if not a.task:
            out("ERROR kind=no-task msg=launch needs --task T or --all-ready")
            sys.exit(E_NORUN)
        ids = [find_task(st, a.task, a)["id"]]
    worst = E_OK
    for tid in ids:
        t = find_task(st, tid, a)
        rc = one_launch(root, run, d, st, t, host, a)
        if rc and not worst:
            worst = rc
    sys.exit(worst)


# ---------------------------------------------------------------- reap / chase / stop

def reap_one(root, run, d, st, t):
    tid = t["id"]
    hp, hstat, hbytes = handoff_state(d, t)
    pid = t.get("pid") or read_pid(d, tid)
    alive = pid_alive(pid) if pid else None
    code = read_exit(d, tid)
    host = t.get("host") or str(t.get("session", "")).split(":")[0]
    obj = last_json(read_text(os.path.join(d, "logs", tid + ".out.jsonl")))
    state = "finished" if hstat else "running" if alive is True else \
            "dead-unclean" if pid else "not-launched"
    if not hstat and alive is None and pid:
        state = "dead-unclean"
    sid, skey = read_session(obj, host)
    stored = t.get("hostSession") or "%s:%s" % (host, pid or "-")
    out("TASK=%s state=%s host_session=%s exit=%s" % (
        tid, state, sid or stored, code if code is not None else "unknown"))
    out("  pid=%s alive=%s host=%s handoff=%s log=%s" % (
        pid or "-", {True: "yes", False: "no", None: "unknown"}[alive], host or "-",
        "%s(%s)" % (rel(d, hp), hstat or "absent") if hstat or hbytes else "absent",
        rel(d, os.path.join(d, "logs", tid + ".out.jsonl"))))
    if obj:
        # Claude's spellings are cited; the alternates are a tolerant read, labelled as such here
        # rather than in the table, because no vendor page for the other hosts documents them.
        out("  RESULT session_id=%s key=%s is_error=%s subtype=%s cost=%s" % (
            sid or "-", skey,
            first_of(obj, "is_error", "isError"),
            first_of(obj, "subtype", "stop_reason", "stopReason") or "-",
            first_of(obj, "total_cost_usd", "totalCostUsd", "cost_usd", "costUSD")))
    else:
        out("  RESULT=no-json-result note=child-wrote-no-final-result-object")
    if sid and state == "finished" and sid not in str(stored):
        patch_state(d, tid, hostSession="%s:%s" % (host, sid))
        if code is not None:
            patch_state(d, tid, exit=code)
        if t.get("status") not in ("done", "partial", "blocked", "failed"):
            engine(["sent", "--task", tid, "--session", "%s:%s" % (host, sid)], root, run)
        out("  REWROTE session=%s:%s via=fan.py sent" % (host, sid))
    elif code is not None and t.get("exit") != code:
        patch_state(d, tid, exit=code)
    if state == "dead-unclean":
        board(root, run, tid, "attention",
              "%s died on %s with no handoff - chase it or re-dispatch" % (tid, host or "?"))
    elif state == "finished":
        board(root, run, tid, "report", "%s handoff on disk (%dB, STATUS=%s)" % (tid, hbytes, hstat))
    return state


def cmd_reap(a):
    root, run, d, st = open_run(a)
    if a.task:
        targets = [find_task(st, a.task, a)]
    else:
        targets = [t for t in st["tasks"] if t.get("pid") or t.get("host")]
        if not targets:
            out("NONE TRACKED note=no host children launched in this run yet")
            sys.exit(E_OK)
    tally = {}
    for t in targets:
        s = reap_one(root, run, d, st, t)
        tally[s] = tally.get(s, 0) + 1
    out("REAP " + " ".join("%s=%d" % kv for kv in sorted(tally.items())))
    sys.exit(E_OK)


def cmd_chase(a):
    root, run, d, st, t = need_task(a)
    tid = t["id"]
    text = (a.text or "").strip()
    if not text:
        out("ERROR kind=bad-args msg=chase needs --text \"...\"")
        sys.exit(E_ASSERT)
    host = host_name(a.host) if a.host and a.host != "auto" else \
        (t.get("host") or str(t.get("session", "")).split(":")[0] or pick_host("auto", root, run, d))
    host = host_name(host or "mock")
    spec = HOSTS[host]
    stored = str(t.get("hostSession") or t.get("session") or "")
    tail = stored.split(":", 1)[1] if ":" in stored else ""
    rec = (probe(host) if a.dry else get_probe(root, run, d, host)) if spec["kind"] == "cli" \
        else {"flags": {}}
    respell = resume_flag(host, rec)
    resumable = bool(respell) and bool(tail) and not tail.isdigit()
    suffix = ".chase"
    hp, hstat, _n = handoff_state(d, t)
    if resumable:
        payload = text
        path_note = "resume=%s" % tail
    else:
        prev = read_text(hp) if os.path.isfile(hp) else ""
        # the engine's own dispatch bytes stay in front: they carry the handoff path and the report
        # protocol, which the child needs whatever turn it is. hosts.py never re-renders them.
        base = read_text(os.path.join(d, "prompts", tid + ".txt"))
        payload = (((base.rstrip() + "\n\n") if base.strip() else "") + text +
                   "\n\n--- previous handoff ---\n" + (prev or "(no handoff on disk)"))
        path_note = "relaunch reason=%s" % ("flag-unverified" if not respell
                                           else "no-real-session-id-yet")
    prompt = os.path.join(d, "prompts", tid + suffix + ".txt")
    if a.dry:
        out("NOTE dry=yes wrote=no prompt=%s bytes=%d" % (rel(d, prompt),
                                                         len(payload.encode("utf-8"))))
    else:
        ensure_dirs(d)
        with io.open(prompt, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
    out("CHASE %s host=%s path=%s bytes=%d" % (tid, host, "resume" if resumable else "relaunch",
                                             len(payload.encode("utf-8"))))
    out("  %s prompt=%s" % (path_note, rel(d, prompt)))
    a2 = _LaunchOpts(model=getattr(a, "model", ""), force=getattr(a, "force", False),
                     allow_unverified=a.allow_unverified, dry=a.dry)
    rc = one_launch(root, run, d, st, t, host, a2, suffix=suffix, stdin_prompt=prompt,
                    resume=(tail if resumable else ""),
                    extra_note="chase %s path=%s (handoff was %s)" % (
                        tid, "resume" if resumable else "relaunch", hstat or "absent"))
    if rc == E_OK and not a.dry and t.get("status") in ("done", "partial"):
        out("NOTE status=%s kept; re-run fan.py done --task %s after the child closes" % (
            t["status"], tid))
    sys.exit(rc)


class _LaunchOpts(object):
    """Small stand-in so chase can reuse one_launch's gate/spawn path without argparse noise."""

    def __init__(self, model="", force=False, allow_unverified=False, dry=False):
        self.model = model
        self.force = force
        self.allow_unverified = allow_unverified
        self.dry = dry


def escalate(posix_sig, win_label, pid, deadline):
    """Send one signal, then wait for the pid to disappear. Returns (gone, how-it-happened)."""
    note, killed = "", False
    if os.name == "nt":
        if win_label == "ctrl_break":
            # Only lands when the child shares a console; a DETACHED_PROCESS one usually refuses.
            try:
                os.kill(pid, getattr(signal, "CTRL_BREAK_EVENT", 2))
            except OSError as exc:
                note = "ctrl-break=unusable(%s)" % exc.__class__.__name__
        elif win_label in ("taskkill", "taskkill_force"):
            forced = win_label.endswith("force")
            args = ["taskkill", "/PID", str(pid), "/T"] + (["/F"] if forced else [])
            try:
                p = subprocess.run(args, capture_output=True, text=True, timeout=30,
                                   stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
                killed = p.returncode == 0
                note = "via=taskkill%s" % ("-F" if forced else "")
            except (subprocess.TimeoutExpired, OSError):
                note = "via=taskkill-unavailable"
    else:
        try:
            if hasattr(os, "killpg"):
                os.killpg(pid, posix_sig)      # the child leads its own session (start_new_session)
            else:
                os.kill(pid, posix_sig)
        except OSError:
            try:
                os.kill(pid, posix_sig)
            except OSError as exc:
                note = "signal=failed(%s)" % exc.__class__.__name__
    end = time.time() + deadline
    while time.time() < end:
        if pid_alive(pid) is False:
            return True, note
        time.sleep(0.2)
    if killed and pid_alive(pid) is None:
        return True, note + " liveness-probe=unknown"
    return pid_alive(pid) is False, note


def stop_semantics(host):
    """What this host is *documented* to do when signalled - and what we assume when nothing says.

    Only Claude Code publishes a stop contract: SIGINT ends the current turn and the run still
    records its result object, while SIGTERM tears the process down with 143 and no result. Nothing
    equivalent is documented for the Grok/Cursor CLI or the Qoder CLI, so the same escalation is used
    for them and the outcome is read back from disk (result JSON or handoff file) instead of being
    inferred from the signal that supposedly landed. A child that vanishes with neither is reported
    `dead-unclean` by reap, which is the honest answer, not "stopped cleanly".
    """
    return {
        "claude": "SIGINT ends the turn and records a result; SIGTERM exits 143 with no result",
        "cursor": "no vendor stop contract: SIGINT then SIGTERM, verdict from result JSON or handoff",
        "qodercli": "no vendor stop contract: SIGINT then SIGTERM, verdict from result JSON or handoff",
        "mock": "test double: SIGINT is enough; it has already written its handoff",
    }.get(host, "no host recorded: signals go to the pid we stored, verdict from disk")


def cmd_stop(a):
    root, run, d, st, t = need_task(a)
    tid = t["id"]
    host = t.get("host") or str(t.get("session", "")).split(":")[0]
    pid = t.get("pid") or read_pid(d, tid)
    if not pid:
        out("STOP %s pid=none signal=0 action=noop note=child-never-launched" % tid)
        sys.exit(E_OK)
    pid = int(pid)
    out("NOTE host=%s stop-semantics=%s" % (host or "-", stop_semantics(host)))
    if pid_alive(pid) is False:
        out("STOP %s pid=%d signal=0 action=noop note=already-exited" % (tid, pid))
        sys.exit(E_OK)
    # SIGINT first for every host: it is the only one with a documented graceful-turn-end, and it is
    # the least destructive thing that still reaches a process group.
    dead, note = escalate(signal.SIGINT, "ctrl_break", pid, KILL_WAIT)
    out("STOP %s pid=%d signal=%d note=%s" % (tid, pid, int(getattr(signal, "SIGINT", 2)),
                                            note or ("stopped" if dead else "still-alive")))
    if dead:
        board(root, run, tid, "attention", "%s child stopped on the first signal" % tid)
        out("FINAL reap-state=%s" % reap_one(root, run, d, st, t))
        sys.exit(E_OK)
    dead, note = escalate(signal.SIGTERM, "taskkill", pid, KILL_WAIT)
    out("STOP %s pid=%d signal=%d note=%s" % (tid, pid, int(getattr(signal, "SIGTERM", 15)),
                                            note or ("stopped" if dead else "still-alive")))
    if dead:
        board(root, run, tid, "attention", "%s child stopped on the second signal" % tid)
        out("FINAL reap-state=%s" % reap_one(root, run, d, st, t))
        sys.exit(E_OK)
    dead, note = escalate(getattr(signal, "SIGKILL", 9), "taskkill_force", pid, KILL_WAIT)
    out("STOP %s pid=%d signal=9 note=%s" % (tid, pid, note or ("killed" if dead else "unkillable")))
    board(root, run, tid, "blocker", "%s child needed a forced kill" % tid)
    # Read the truth back rather than trusting the signal: a killed child that left no result object
    # and no handoff is `dead-unclean`, which is what the operator needs to see after a forced kill.
    out("FINAL reap-state=%s" % reap_one(root, run, d, st, t))
    sys.exit(E_OK if dead else E_ASSERT)


SHIM_HELP = '''#!/usr/bin/env python3
"""Shim host used by hosts.py selftest: a fake agent CLI whose --help text is fixed.

With no arguments (or `--help`) it prints the help the runtime probe greps. As a child it reads the
prompt on stdin, writes a result object to stdout shaped like a headless agent CLI, and exits 0 -
which is what the detached launch/reap path is asked to prove. Env knobs the selftest sets:

  FANOUT_SHIM_FLAGS        the flag names its --help advertises
  FANOUT_SHIM_SESSION_KEY  which key the result object puts the id under (session_id | sessionId)
  FANOUT_SHIM_SESSION_ID   the id value
  FANOUT_SHIM_HANDOFF      a path: write a valid 6-field handoff there (state=finished), else skip it
"""
import json
import os
import sys

FLAGS = os.environ.get("FANOUT_SHIM_FLAGS", "-p --print")
if "--help" in sys.argv[1:] or len(sys.argv) < 2:
    print("usage: shim [%s] [prompt on stdin]" % FLAGS)
    sys.exit(0)
data = ""
try:
    data = sys.stdin.read() or ""
except Exception:
    data = ""
print("shim saw %d prompt bytes" % len(data.encode("utf-8")))
handoff = os.environ.get("FANOUT_SHIM_HANDOFF", "")
if handoff:
    with open(handoff, "w", encoding="utf-8", newline="\\n") as fh:
        fh.write("STATUS: done\\nSUMMARY: shim child finished\\nFILES: none\\n"
                 "VERIFY: shim exit 0\\nNOTES: test double\\nANSWER: shim done\\n")
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "total_cost_usd": 0.0,
                  os.environ.get("FANOUT_SHIM_SESSION_KEY", "session_id"):
                      os.environ.get("FANOUT_SHIM_SESSION_ID", "shim-session-1")},
                 ensure_ascii=False))
sys.exit(0)
'''


def cmd_selftest(a):
    oks, bads = [], []

    def check(cond, label):
        (oks if cond else bads).append(label)
        if not cond:
            out("FAIL " + label)

    def call(args, root="", run="", env=None):
        cmd = [PY, "-I", os.path.abspath(__file__)] + list(args)
        if root:
            cmd += ["--root", root]
        if run:
            cmd += ["--run", run]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=240,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                           env=dict(os.environ, **(env or {})))
        return p.returncode, (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")

    def fan(args, root, run=""):
        cmd = [PY, "-I", FAN] + list(args) + ["--root", root]
        if run:
            cmd += ["--run", run]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=240,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")

    tmp = tempfile.mkdtemp(prefix="fanout-hosts-selftest-")
    sleeper = None
    try:
        rc, text = fan(["init", "--name", "hosts-selftest", "--kind", "code"], tmp)
        check(rc == 0 and "RUN=" in text, "fan.py init in a temp dir")
        run = re.search(r"^RUN=(\S+)", text, re.M).group(1) if "RUN=" in text else "latest"
        d = os.path.join(tmp, ".fanout", run)
        rc, text = fan(["task", "--id", "T01", "--title", "mock slice", "--spec",
                        "Write the small file the spec names.", "--owns", "mock/T01-note.md",
                        "--accept", "hosts.py selftest"], tmp, run)
        check(rc == 0 and "TASK=T01" in text, "fan.py task T01")
        rc, text = fan(["task", "--id", "T02", "--title", "stop target", "--spec", "sleep",
                        "--owns", "mock/T02-note.md"], tmp, run)
        check(rc == 0, "fan.py task T02")
        rc, text = fan(["task", "--id", "T03", "--title", "silent child", "--spec", "sleep",
                        "--owns", "mock/T03-note.md"], tmp, run)
        check(rc == 0, "fan.py task T03")
        rc, text = fan(["plan"], tmp, run)
        check(rc == 0 and "WAVE" in text.upper(), "fan.py plan")

        # -- host table integrity: five hosts, every flag evidence-backed and actually emittable --
        check(tuple(ORDER) == ("qoder", "qodercli", "claude", "cursor", "mock"),
              "ORDER is the five documented hosts in auto-preference order")
        for host in ORDER + ("absent", "shim"):
            spec = HOSTS.get(host)
            check(isinstance(spec, dict), "HOSTS has an entry for " + host)
            if not spec:
                continue
            check(spec["kind"] in ("mcp", "cli", "test"), "%s kind is mcp|cli|test" % host)
            check(isinstance(spec["bin"], list), "%s bin is a candidate list" % host)
            check(isinstance(spec["flags"], list), "%s flags is a list" % host)
            check(isinstance(spec.get("session_keys"), (list, tuple)),
                  "%s declares its session-id key order" % host)
            check(bool(spec["note"]), "%s says what it is" % host)
            if spec["kind"] == "cli":
                check(callable(spec["argv"]), "%s has a build_argv" % host)
            else:
                check(spec["argv"] is None, "%s builds no argv (%s host)" % (host, spec["kind"]))
            for f in spec["flags"]:
                check(f["name"].startswith("-"), "%s flag %s looks like a flag" % (host, f["name"]))
                check(bool(f["aliases"]) and f["name"] in f["aliases"],
                      "%s %s lists itself among its aliases" % (host, f["name"]))
                # Every flag must name where it came from: a vendor URL, the collected facts file,
                # the fixture label, or this box's own `--help` output - which is the strongest.
                cited = ("code.claude.com" in f["note"] or "host-facts.md" in f["note"]
                         or "forum.cursor.com" in f["note"] or "fixture" in f["note"]
                         or "`qoder --help`" in f["note"])
                check(bool(f["note"]) and cited, "%s %s carries its evidence" % (host, f["name"]))
                check(not (f["required"] and f["opt"]),
                      "%s %s: a required flag takes no value" % (host, f["name"]))
        check(HOSTS["cursor"]["bin"] == ["grok", "agent", "cursor-agent"],
              "cursor probes grok, then agent, then the legacy name")
        check(HOSTS["qodercli"]["bin"] == ["qoder"] and HOSTS["qodercli"]["kind"] == "cli",
              "qodercli is the fifth host, on the `qoder` binary")
        cflag = {f["name"]: f for f in HOSTS["cursor"]["flags"]}
        for name in ("--force", "--approve-mcps", "--stream-partial-output"):
            check(name in cflag and not cflag[name]["required"],
                  "cursor %s is optional-only, never required" % name)
            check("optional-only" in cflag[name]["note"] or "unverified" in cflag[name]["note"],
                  "cursor %s is labelled unverified" % name)
        for name in ("--always-approve", "--allow", "--deny"):
            check(name in cflag, "cursor carries the unattended story in " + name)
        lflag = {f["name"]: f for f in HOSTS["claude"]["flags"]}
        check("--permission-prompts" in lflag, "claude carries --permission-prompts")
        check(HOSTS["claude"]["defaults"].get("permission_prompts") == "none",
              "claude defaults to no prompts - an unattended child must not hang")
        check("--allowedTools" in lflag, "claude carries a scoped --allowedTools")
        check(HOSTS["qoder"]["kind"] == "mcp" and not HOSTS["qoder"]["bin"],
              "qoder stays the MCP host this script never launches")

        # -- every table flag is reachable through its builder, and the prompt never rides argv --
        for host in ORDER + ("shim",):
            spec = HOSTS[host]
            if spec["kind"] != "cli" or not spec["flags"]:
                continue
            opts = {"bin": "X", "have": dict((f["name"], f["aliases"][0]) for f in spec["flags"])}
            for f in spec["flags"]:
                # "force" is left out on purpose: it supersedes the narrow permission options, so a
                # sweep that sets everything at once cannot show those flags are reachable. The
                # blanket-approval path gets its own assertions below.
                if f["opt"] and f["opt"] != "force":
                    opts[f["opt"]] = True if f["bool"] else "v"
            argv = spec["argv"]("PROMPT.txt", opts)
            forced = dict(opts, force=True)
            argv_f = spec["argv"]("PROMPT.txt", forced)
            for f in spec["flags"]:
                got, base = (argv_f, "with --force") if f["opt"] == "force" else (argv, "by default")
                check(f["aliases"][0] in got,
                      "%s emits %s as %s %s" % (host, f["name"], f["aliases"][0], base))
            check(not any("PROMPT" in a for a in argv), "%s keeps the prompt off argv" % host)

        # -- the dual session-id reader: session_id (Claude) vs sessionId (Grok/Cursor) --
        check(read_session({"session_id": "aa"}, "claude") == ("aa", "session_id"),
              "reap reads claude's session_id")
        check(read_session({"sessionId": "bb"}, "cursor") == ("bb", "sessionId"),
              "reap reads the cursor/grok sessionId spelling")
        check(read_session({"sessionId": "cc"}, "qodercli") == ("cc", "sessionId"),
              "reap falls through to the generic scan for an undocumented host")
        check(read_session({"session": {"id": "dd"}}, "qodercli") == ("dd", "session.id"),
              "reap reads one nesting level instead of guessing")
        check(read_session({"session_id": "", "sessionId": "ee"}, "claude") == ("ee", "sessionId"),
              "reap skips an empty id rather than storing it")
        check(read_session({"result": "x"}, "claude") == ("", "none"),
              "reap reports no id rather than inventing one")
        rec = {"flags": {"--print": True, "--resume": True}, "aliases": {"--print": "-p"}}
        check(verified_flags(rec, "claude") == {"--print": "-p", "--resume": "--resume"},
              "verified_flags maps canonical names to the spellings that were seen")
        check(resume_flag("cursor", {"flags": {"-r": True}, "aliases": {"-r": "-r"}}) == "-r",
              "resume_flag reads the cursor/grok -r spelling from the table, not a hardcoded name")
        check(resume_flag("claude", {"flags": {"--resume": True}, "aliases": {}}) == "--resume",
              "resume_flag reads claude's --resume")
        check(resume_flag("mock", {}) == "", "a host with no resume flag in the table claims none")
        forced_argv = [None, []]
        forced = {"bin": "qoder", "have": dict((f["name"], f["aliases"][0])
                                               for f in HOSTS["qodercli"]["flags"]),
                  "output_format": "json", "permission_mode": "accept_edits", "cwd": "d",
                  "allowed_tools": "Read", "force": True}
        forced_argv = [None, HOSTS["qodercli"]["argv"]("P.txt", forced)]
        check("--dangerously-skip-permissions" in forced_argv[1],
              "--force emits the blanket approval flag")
        check("--permission-mode" not in " ".join(forced_argv[1]),
              "--force drops the narrow permission options instead of stacking them")
        check(flag_in_help("usage: shim [-p --print --resume]", {"aliases": ["--resume"]})
              == "--resume", "the probe reads a flag that closes a bracket group in --help")
        check(flag_in_help("usage: x (-c|--continue) --model <m>", {"aliases": ["--continue"]})
              == "--continue", "the probe reads a flag inside an alternation group")
        check(flag_in_help("usage: x --print-all --output_format", {"aliases": ["--print",
              "--output-format"]}) == "", "the probe ignores a prefix match and an underscore twin")
        check("SIGINT" in stop_semantics("claude") and "143" in stop_semantics("claude"),
              "claude stop semantics are the documented ones")
        check("no vendor stop contract" in stop_semantics("cursor"),
              "cursor stop semantics admit there is no documented contract")
        check(pick_host("auto", tmp, run, d) in ORDER, "auto picks a table host")

        # -- launch must refuse a host whose binary is not there --
        rc, text = call(["launch", "--task", "T01", "--host", "absent"], tmp, run)
        check(rc == E_NOBIN and "bin=absent" in text and "Traceback" not in text,
              "launch refuses an absent binary with exit 2")

        # -- detect: five hosts, and `ready` must agree with what PATH actually holds --
        rc, text = call(["detect"])
        found = dict((m[0], m[3]) for m in re.findall(
            r"^HOST (\w+) bin=(\S+) kind=(\S+) ready=(\S+)", text, re.M))
        check(rc == 0 and len(found) == len(ORDER), "detect lists %d hosts (got %d)"
              % (len(ORDER), len(found)))
        check("mock" in found and found.get("mock", "").endswith("yes"), "detect marks mock ready")
        for host in ("claude", "cursor", "qodercli"):
            if host not in found:
                check(False, "detect lists " + host)
                continue
            want = "yes" if bin_path(host) else "no"
            check("ready=%s" % want in text.split("HOST %s " % host)[1].split("\n")[0],
                  "detect %s ready matches PATH lookup (%s)" % (host, want))
        check("HOST qoder bin=absent kind=mcp ready=no" in text, "detect qoder ready=no unannounced")
        rc, text = call(["detect"], env={"FANOUT_QODER_MCP": "1"})
        check("HOST qoder bin=absent kind=mcp ready=yes" in text, "detect qoder obeys FANOUT_QODER_MCP")

        # -- verify: absent host is exit 2, the shim proves the runtime probe --
        rc, text = call(["verify", "--host", "absent"], tmp, run)
        check(rc == E_NOBIN and "bin=absent" in text, "verify on an absent host exits 2")
        rc, text = call(["verify", "--host", "mock"], tmp, run)
        check(rc == E_OK and "VERIFY host=mock pass=0 fail=0" in text, "verify mock is green, no flags")
        shim = os.path.join(tmp, "shim.py")
        with io.open(shim, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(SHIM_HELP)
        rc, text = call(["verify", "--host", "shim", "--refresh"], tmp, run,
                        env={"FANOUT_BIN_SHIM": shim, "FANOUT_SHIM_FLAGS": "-p --print --model X"})
        check(rc == E_OK and "FLAG -p ok" not in text and "FLAG --print ok" in text,
              "verify accepts a flag named in the runtime --help")
        check("FLAG --resume MISSING(optional)" in text, "verify labels an absent optional flag")
        check(os.path.isfile(cache_path(d)), "verify wrote %s" % CACHE)
        rc, text = call(["verify", "--host", "shim", "--refresh"], tmp, run,
                        env={"FANOUT_BIN_SHIM": shim, "FANOUT_SHIM_FLAGS": "--model X"})
        check(rc == E_ASSERT and "FLAG --print MISSING" in text, "verify fails a missing required flag")
        rc, text = call(["launch", "--task", "T01", "--host", "shim"], tmp, run,
                        env={"FANOUT_BIN_SHIM": shim, "FANOUT_SHIM_FLAGS": "--model X"})
        check(rc == E_ASSERT and "refused" in text, "launch refuses an unverified required flag")
        rc, text = call(["verify", "--host", "nope"], tmp, run)
        check(rc == E_ASSERT and "bad-host" in text, "verify rejects an unknown host name")

        # -- build: the prompt is fan.py's bytes, not a re-render --
        rc, text = call(["build", "--task", "T01", "--host", "mock"], tmp, run)
        pm = re.search(r"^PROMPT=(\S+)", text, re.M)
        check(rc == E_OK and bool(pm), "build prints PROMPT= and exits 0")
        pfile = pm.group(1) if pm else ""
        check(os.path.isfile(pfile) and "You are worker T01" in read_text(pfile),
              "build wrote the fan.py prompt verbatim")
        check("handoff:" in read_text(pfile) and "FILES:" in read_text(pfile),
              "the prompt carries the handoff path and the FILES expectation")
        check("COMMAND=" in text and "PROMPT-TRANSPORT=stdin" in text, "build prints the COMMAND line")
        twin = os.path.join(tmp, "twin.txt")
        fan(["dispatch", "--task", "T01", "--out", twin], tmp, run)
        check(read_text(twin) == read_text(pfile), "hosts.py prompt == fan.py dispatch --out bytes")

        # -- dry run: prints the command, touches nothing --
        before = sorted(os.listdir(os.path.join(d, "pids"))) if os.path.isdir(os.path.join(d, "pids")) else []
        rc, text = call(["launch", "--task", "T01", "--host", "mock", "--dry"], tmp, run)
        check(rc == E_OK and "DRY" in text.upper() and "dry=yes" in text, "launch --dry reports and returns")
        after = sorted(os.listdir(os.path.join(d, "pids"))) if os.path.isdir(os.path.join(d, "pids")) else []
        check(before == after, "launch --dry created no pid/log state")
        clean = tempfile.mkdtemp(prefix="fanout-hosts-dry-")
        try:
            rc, text = fan(["init", "--name", "dry", "--kind", "code"], clean)
            drun = re.search(r"^RUN=(\S+)", text, re.M).group(1)
            fan(["task", "--id", "T01", "--title", "t", "--spec", "s", "--owns", "x.md"], clean, drun)
            fan(["plan"], clean, drun)
            dd = os.path.join(clean, ".fanout", drun)
            logs = [os.path.join(dd, s) for s in ("logs", "pids", "mock")]
            for x, extra in (("build", []), ("launch", []), ("chase", ["--text", "more"])):
                rc, text = call([x, "--task", "T01", "--host", "qodercli", "--dry"] + extra,
                                clean, drun)
                check(rc in (E_OK, E_NOBIN) and "dry=yes" in text, "%s --dry runs clean" % x)
            pf = os.path.join(dd, "prompts")
            check(not (os.path.isdir(pf) and os.listdir(pf)),
                  "dry build/launch/chase left the prompt dir untouched")
            check(not os.path.isfile(cache_path(dd)), "%s --dry wrote no %s" % ("launch", CACHE))
            check(not any(os.listdir(x) for x in logs if os.path.isdir(x)),
                  "dry wrote no log/pid/mock files")
            check(sorted(os.listdir(os.path.join(dd, "prompts"))) == [] if
                  os.path.isdir(os.path.join(dd, "prompts")) else True,
                  "dry wrote no prompt file")
        finally:
            shutil.rmtree(clean, ignore_errors=True)
        check("ready" in (load_state(d)["tasks"][0]["status"]), "launch --dry left status=ready")

        # The runner has no vendor CLI on PATH and the author's box does, so the absent-binary leg
        # is forced here rather than inherited from the machine: `bin_path` honours a
        # FANOUT_BIN_<HOST> override, and a path that does not exist resolves to "absent".
        pid_dir = os.path.join(d, "pids")
        had = sorted(os.listdir(pid_dir)) if os.path.isdir(pid_dir) else []
        rc, text = call(["launch", "--task", "T01", "--host", "qodercli", "--dry"], tmp, run,
                        env={"FANOUT_BIN_QODERCLI": os.path.join(tmp, "no-such-qoder-cli")})
        check(rc == E_NOBIN and "bin=absent" in text and "dry=yes" in text,
              "launch --dry on an absent host refuses, says so, and still reports dry=yes")
        has = sorted(os.listdir(pid_dir)) if os.path.isdir(pid_dir) else []
        check(had == has, "an absent-host dry launch wrote no pid state")
        rc, text = call(["launch", "--task", "T01", "--host", "qodercli", "--dry"], tmp, run)
        check(rc in (E_OK, E_NOBIN, E_ASSERT), "launch --dry on the real host returns a known code")

        # Liveness before signalling: a zombie is not a running worker (see pid_alive).
        quick = spawn([PY, "-I", "-c", "raise SystemExit(0)"], tmp, "",
                      os.path.join(d, "logs", "T00.out.jsonl"),
                      os.path.join(d, "logs", "T00.err.txt"))
        settled = False
        for _i in range(60):
            if pid_alive(quick) is False:
                settled = True
                break
            time.sleep(0.1)
        check(bool(quick) and settled, "an exited, unreaped child reads as not alive")

        # -- launch -> reap -> done -> fold, the whole loop on the mock host --
        rc, text = call(["launch", "--task", "T01", "--host", "mock"], tmp, run)
        pid = re.search(r"^LAUNCH T01 pid=(\d+)", text, re.M)
        check(rc == E_OK and bool(pid) and "log=logs/T01.out.jsonl" in text, "launch mock child")
        state = ""
        for _i in range(100):
            rc, text = call(["reap", "--task", "T01"], tmp, run)
            state = (re.search(r"^TASK=T01 state=(\S+)", text, re.M) or [None, ""])[1] \
                if re.search(r"^TASK=T01 state=(\S+)", text, re.M) else ""
            if state in ("finished", "dead-unclean"):
                break
            time.sleep(0.2)
        check(state == "finished", "reap sees the handoff land (state=%s)" % state)
        check("exit=0" in text, "reap reports the child exit code 0")
        check("mock-T01-" in text and "host_session=mock-T01-" in text,
              "reap rewrote the session ref to the real id")
        st = load_state(d)
        t1 = st["tasks"][0]
        check(t1.get("host") == "mock" and t1.get("pid"), "run.json carries host/pid keys")
        check(GUARD[0] in t1 and t1["status"] == "dispatched", "engine still owns status")
        check(os.path.isfile(os.path.join(d, "mock", "deliverables", "T01.md")),
              "mock child wrote its deliverable")
        mp = os.path.join(d, "mock", "T01")
        msrc = io.open(mp, encoding="utf-8").read() if os.path.isfile(mp) else ""
        check(msrc.count("time.sleep(hold)") == 1 and 'os.environ.get("FANOUT_MOCK_DELAY")' in msrc
              and msrc.count("if hold and label ==") == 1,
              "the double reads FANOUT_MOCK_DELAY and holds exactly once, on a launch turn only: a "
              "second block would double the delay the docs GIF is timed against")
        rc, text = call(["build", "--task", "T01", "--host", "mock", "--dry"], tmp, run)
        av = (re.search(r"^ARGV=(.*)", text, re.M) or [None, ""])[1].replace(os.sep, "/")
        check(mp.replace(os.sep, "/") in av and "mock/T01.py" not in av,
              "build --dry prints the double launch actually writes, not a path one suffix away")
        rc, text = call(["reap"], tmp, run)
        check(rc == E_OK and "REAP finished=1" in text, "reap with no --task tallies the run")
        rc, text = fan(["done", "--task", "T01"], tmp, run)
        check(rc == 0 and "status=done" in text, "fan.py done closes the mock task")
        rc, text = fan(["fold", "--skip-global-verify"], tmp, run)
        check(rc == 0 and os.path.isfile(os.path.join(d, "FOLD.md")), "fan.py fold wrote FOLD.md")
        check("done=1" in text, "fold counts the closed task")

        # -- chase: the mock has no verified --resume, so it relaunches with the handoff --
        rc, text = call(["chase", "--task", "T01", "--host", "mock",
                         "--text", "one more turn, same slice"], tmp, run)
        check(rc == E_OK and "path=relaunch" in text, "chase falls back to a relaunch child")
        payload = read_text(os.path.join(d, "prompts", "T01.chase.txt"))
        check("--- previous handoff ---" in payload and "one more turn" in payload,
              "chase prompt = new text + previous handoff")
        settled = False
        for _i in range(100):
            if "chase turn" in read_text(os.path.join(d, "handoff", "T01.md")):
                settled = True
                break
            time.sleep(0.2)
        check(settled, "the chase child rewrote the handoff")
        rc, text = call(["reap", "--task", "T01"], tmp, run)
        check("state=finished" in text, "reap after chase is still finished")

        # -- stop: a real detached child, killed through the same code path a CLI host uses --
        sleeper = spawn([PY, "-I", "-c", "import time; time.sleep(120)"], tmp, "",
                        os.path.join(d, "logs", "T02.out.jsonl"),
                        os.path.join(d, "logs", "T02.err.txt"))
        check(bool(sleeper) and pid_alive(sleeper) is True, "spawn started a detached child")
        with io.open(os.path.join(d, "pids", "T02.pid"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("%d\n" % sleeper)
        patch_state(d, "T02", host="mock", pid=sleeper, hostSession="mock:%d" % sleeper)
        rc, text = call(["stop", "--task", "T02"], tmp, run)
        check(rc == E_OK and re.search(r"^STOP T02 pid=%d signal=" % sleeper, text, re.M) is not None,
              "stop reports the signal it sent")
        check(pid_alive(sleeper) is False, "the child is gone after stop")
        sleeper = None
        rc, text = call(["stop", "--task", "T01"], tmp, run)
        check(rc == E_OK and "signal=" in text, "stop on an already-exited child is a no-op")
        rc, text = call(["stop", "--task", "T03"], tmp, run)
        check(rc == E_OK and "pid=none" in text and "action=noop" in text,
              "stop on a task that never launched names the no-op instead of inventing a signal")

        # A cached verdict belongs to the file it probed, so the child scenarios get their own shim:
        # reusing `shim` here would inherit the "required flag missing" cache the last verify wrote.
        shim2 = os.path.join(tmp, "shim-cli.py")
        with io.open(shim2, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(SHIM_HELP)
        rc, text = call(["verify", "--host", "shim", "--refresh"], tmp, run,
                        env={"FANOUT_BIN_SHIM": shim, "FANOUT_SHIM_FLAGS": "-p --print"})
        with io.open(shim, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n# rewritten after the cache was written\n")
        rc, text = call(["verify", "--host", "shim"], tmp, run,
                        env={"FANOUT_BIN_SHIM": shim,
                             "FANOUT_SHIM_FLAGS": "-p --print --resume Y"})
        check(rc == E_OK and "FLAG --resume ok" in text,
              "a changed binary invalidates the cached verdict (rc=%d)" % rc)
        # -- a detached CLI-shaped child that reports its id as `sessionId`, the grok/cursor spelling --
        rc, text = call(["launch", "--task", "T02", "--host", "shim"], tmp, run, env={
            "FANOUT_BIN_SHIM": shim2, "FANOUT_SHIM_FLAGS": "-p --print --output-format --resume",
            "FANOUT_SHIM_SESSION_KEY": "sessionId", "FANOUT_SHIM_SESSION_ID": "shim-camel-1",
            "FANOUT_SHIM_HANDOFF": os.path.join(d, "handoff", "T02.md")})
        check(rc == E_OK and re.search(r"^LAUNCH T02 pid=\d+ host=shim", text, re.M) is not None,
              "launch starts a detached CLI-shaped child (rc=%d %s)" % (
                  rc, (text.strip().splitlines() or ["no output"])[0][:80]))
        check("prompt=prompts/T02.txt" in text.replace(os.sep, "/"),
              "the CLI child is handed the prompt as a stdin file, not argv")
        st2 = ""
        for _i in range(100):
            rc, text = call(["reap", "--task", "T02"], tmp, run)
            m = re.search(r"^TASK=T02 state=(\S+)", text, re.M)
            st2 = m.group(1) if m else ""
            if st2 in ("finished", "dead-unclean"):
                break
            time.sleep(0.2)
        check(st2 == "finished", "reap waits for the shim handoff (state=%s)" % st2)
        check("key=sessionId" in text, "reap names the key it read the id from")
        check("host_session=shim-camel-1" in text,
              "reap reads a camelCase sessionId off a detached child (not only session_id)")
        check("REWROTE session=shim:shim-camel-1" in text, "reap rewrites the ref with the real id")
        check(load_state(d)["tasks"][1].get("hostSession") == "shim:shim-camel-1",
              "run.json hostSession carries the sessionId spelling")
        # with a real session id stored, the next turn must ride the resume flag - in the spelling
        # this binary advertised, which is exactly what a hardcoded `--resume` would get wrong
        rc, text = call(["chase", "--task", "T02", "--host", "shim", "--text", "second turn",
                         "--dry"], tmp, run,
                        env={"FANOUT_BIN_SHIM": shim2,
                             "FANOUT_SHIM_FLAGS": "-p --print --output-format --resume"})
        check(rc == E_OK and "path=resume" in text and "--resume shim-camel-1" in text,
              "chase resumes the session through the verified flag (rc=%d %s)" % (
                  rc, (text.strip().splitlines() or ["no output"])[0][:80]))
        # a child that dies with no handoff and no result must be called what it is
        rc, text = call(["launch", "--task", "T03", "--host", "shim"], tmp, run, env={
            "FANOUT_BIN_SHIM": shim2, "FANOUT_SHIM_FLAGS": "-p --print"})
        sid3 = re.search(r"^LAUNCH T03 pid=(\d+)", text, re.M)
        check(rc == E_OK and bool(sid3), "launch a shim child that will write nothing")
        for _i in range(100):
            rc, text = call(["reap", "--task", "T03"], tmp, run)
            if "state=dead-unclean" in text or "state=finished" in text:
                break
            time.sleep(0.2)
        check("state=dead-unclean" in text, "a dead child with no handoff is dead-unclean")
        check("no-json-result" in text or "key=" in text,
              "reap says no-json-result rather than guessing an id")

        # -- error shapes: 3 for no run / no task, never a traceback --
        empty = tempfile.mkdtemp(prefix="fanout-hosts-norun-")
        try:
            for args in (["reap"], ["build", "--task", "T01"], ["launch", "--task", "T01"],
                         ["stop", "--task", "T01"], ["chase", "--task", "T01", "--text", "x"]):
                rc, text = call(args, empty)
                check(rc == E_NORUN and "kind=no-run" in text and "Traceback" not in text,
                      "%s with no run exits 3" % args[0])
            rc, text = call(["verify", "--host", "absent"], empty)
            check(rc == E_NORUN, "verify without a run still reports exit 3")
        finally:
            shutil.rmtree(empty, ignore_errors=True)
        rc, text = call(["launch", "--task", "T99", "--host", "mock"], tmp, run)
        check(rc == E_NORUN and "kind=no-task" in text, "launch on an unknown task exits 3")

        # -- the board got fed --
        reports = read_text(os.path.join(d, "monitor.jsonl"))
        kinds = re.findall(r'"kind": "(\w+)"', reports)
        check(len(kinds) >= 3 and "turn" in kinds and "report" in kinds,
              "hosts.py emitted board lines (%s)" % ",".join(sorted(set(kinds)) or ["-"]))

        # -- source hygiene: the rules the brief freezes, checked against this file --
        src = read_text(os.path.abspath(__file__))
        allowed = {"argparse", "io", "json", "os", "platform", "re", "shutil", "signal",
                   "subprocess", "sys", "tempfile", "time"}
        used = set(re.findall(r"^(?:import|from)\s+([a-z_][a-z0-9_]*)", src, re.M))
        check(used <= allowed, "imports stay inside the stdlib budget (%s)" % ",".join(sorted(used - allowed)))
        leak = re.findall(r"(?i)(?:[a-z]:[/\\]{1,2}(?:users|documents|home)[/\\]"
                          r"|/home/[a-z]+/|/[Uu]sers/|file:[/]{3})", src)
        check(not leak, "no machine-local path or triple-slash url in the source (%s)"
              % (leak[:2] or "none"))
        check(not re.search(r"subprocess\.\w+\(\s*[\"'][^\"']*[|&]", src), "no shell string launches")
        watch_src = read_text(WATCH)
        wm = re.search(r"^KINDS = \(([^)]*)\)", watch_src, re.M)
        kinds_ok = set(re.findall(r'"(\w+)"', wm.group(1))) if wm else set()
        mine = set(re.findall(r'board\([^,]+,[^,]+,[^,]+,\s*"(\w+)"', src))
        check(bool(kinds_ok) and mine <= kinds_ok, "board kinds are all in watch.py's list (%s)"
              % ",".join(sorted(mine - kinds_ok) or "-"))
        check(sorted(KEYS) == sorted(("exit", "host", "hostSession", "log", "pid")),
              "run.json additions are exactly host/pid/hostSession/exit/log")
    finally:
        if sleeper and pid_alive(sleeper):
            escalate(getattr(signal, "SIGKILL", 9), "taskkill_force", sleeper, 3.0)
        shutil.rmtree(tmp, ignore_errors=True)
    out("SELFTEST pass=%d fail=%d" % (len(oks), len(bads)))
    sys.exit(E_ASSERT if bads else E_OK)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(
        prog="hosts.py", description="host adapter for fan-out builds: start, follow, stop, title "
                                     "a worker child on qoder / qodercli / claude / cursor / mock. "
                                     "The loop and the file transport stay in fan.py.",
        epilog="exit codes: 0 ok | 1 assertion or verification failure | 2 host binary absent | "
               "3 no .fanout run or no such task. Env: FANOUT_QODER_MCP=1 declares the Qoder MCP "
               "tools; FANOUT_BIN_<HOST>=<path> points a host at a specific binary (used by the "
               "selftest shim).")
    sp = ap.add_subparsers(dest="cmd", required=True)

    def common(p, run=True):
        p.add_argument("--root", default="", help="project dir holding .fanout; defaults to walking up")
        if run:
            p.add_argument("--run", default="latest")

    p = sp.add_parser("detect"); common(p, run=False); p.set_defaults(fn=cmd_detect)
    p = sp.add_parser("verify"); common(p)
    p.add_argument("--host", required=True); p.add_argument("--refresh", action="store_true",
                   help="re-probe even if this run already cached a verdict")
    p.set_defaults(fn=cmd_verify)
    p = sp.add_parser("build"); common(p)
    p.add_argument("--task", required=True); p.add_argument("--out", default="")
    p.add_argument("--host", default="auto"); p.add_argument("--dry", action="store_true")
    p.set_defaults(fn=cmd_build)
    p = sp.add_parser("launch"); common(p)
    p.add_argument("--task", default=""); p.add_argument("--host", default="auto")
    p.add_argument("--all-ready", action="store_true"); p.add_argument("--dry", action="store_true")
    p.add_argument("--model", default=""); p.add_argument("--force", action="store_true",
                   help="pass the host's unattended-approval flag if the probe verified it "
                        "(cursor/grok --always-approve, qodercli --dangerously-skip-permissions)")
    p.add_argument("--allow-unverified", action="store_true",
                   help="launch even if a required flag failed the runtime --help probe")
    p.set_defaults(fn=cmd_launch)
    p = sp.add_parser("reap"); common(p); p.add_argument("--task", default="")
    p.set_defaults(fn=cmd_reap)
    p = sp.add_parser("chase"); common(p)
    p.add_argument("--task", required=True); p.add_argument("--text", required=True)
    p.add_argument("--host", default="auto"); p.add_argument("--model", default="")
    p.add_argument("--force", action="store_true"); p.add_argument("--dry", action="store_true")
    p.add_argument("--allow-unverified", action="store_true")
    p.set_defaults(fn=cmd_chase)
    p = sp.add_parser("stop"); common(p); p.add_argument("--task", required=True)
    p.set_defaults(fn=cmd_stop)
    p = sp.add_parser("selftest"); p.set_defaults(fn=cmd_selftest)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(0)



