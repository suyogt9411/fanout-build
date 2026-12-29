#!/usr/bin/env python3
"""demo.py — run the whole loop on a test sample and photograph it. Deterministic, offline.

    python tools/demo.py                       # -> out/demo/ + out/demo/*.png
    python tools/demo.py --keep                # leave the run dir in place, print its path
    python tools/demo.py --no-shots            # skip the screenshots (no Chrome needed)

Seven task entries — five planned units in three dependency waves, plus one duplicate-ownership
probe and one red-gate probe — on the `mock` host: a generated test double that writes a real
deliverable and a real 6-field handoff. No agent binary, no model call, no network, no quota.
This proves the *machinery* end to end and shows the three gates that make the machinery worth
having:

  1. `plan` refuses two tasks that claim the same file                 (COLLISION -> exit 1)
  2. `done` runs the task's `--verify` gate; a red one demotes the close to `partial`
     and `fold` will not digest it as green                            (gate -> verify=fail)
  3. `fold` refuses a task that was green at close and is red now      (DRIFT -> FOLD.md untouched)

`--accept` is the prose rule that lands in the worker's brief; `--verify` is the command the engine
executes. Both are set on every unit here so the transcript shows the difference.

Then it prints the transcript and, if a Chrome/Edge is present, screenshots the live board at the
wave-0 moment, at the DRIFT moment, and at the end. Every number in `docs/unfold.svg` and
`docs/timeline.svg` comes out of this kind of run log, not out of prose.
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

# The screenshots this script produces end up in docs/*.png, published with the repo. Home is
# rewritten to `~` in every path the board prints, so a published frame cannot leak a username.
os.environ["FANOUT_ANON"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
S = os.path.join(ROOT, "scripts")
FAN = [sys.executable, "-I", os.path.join(S, "fan.py")]
HOSTS = [sys.executable, "-I", os.path.join(S, "hosts.py")]
WATCH = [sys.executable, "-I", os.path.join(S, "watch.py")]
SNAP = [sys.executable, "-I", os.path.join(S, "snap.py")]

PARSE = "python -c \"import ast,io;ast.parse(io.open('%s',encoding='utf-8').read())\""
NOTEMPTY = "python -c \"import io,os;assert os.path.getsize('%s')>0 and io.open('%s',encoding='utf-8').read()\""

# id, title, owns, deps, --accept (prose for the brief), --verify (the command that runs), kind
TASKS = [
    ("T01", "storage module", "src/store.py", "", "src/store.py imports clean",
     PARSE % "src/store.py", "code"),
    ("T02", "notes on the schema", "docs/schema.md", "", "docs/schema.md non-empty prose",
     NOTEMPTY % ("docs/schema.md", "docs/schema.md"), "doc"),
    ("T03", "cli wrapper", "src/cli.py", "T01,T02", "src/cli.py imports clean",
     PARSE % "src/cli.py", "code"),
    ("T04", "test sample", "tests/test_store.py", "T01", "the test file parses",
     PARSE % "tests/test_store.py", "code"),
    ("T05", "index page", "docs/index.md", "T03,T04", "docs/index.md over 40 chars",
     "python -c \"import io;assert len(io.open('docs/index.md',encoding='utf-8').read())>40\"", "doc"),
]
COLLIDE = ("T06", "duplicate claim", "src/store.py", "T01", "same file as T01",
           "python --version", "code")
FAILER = ("T07", "task with a red gate", "src/broken.py", "", "broken module still imports",
          "python -c \"raise SystemExit(1)\"", "code")

transcript = []


def state_dir(proj):
    """Resolve `.fanout/latest`, which the engine writes as a one-line pointer file, not a symlink."""
    base = os.path.join(proj, ".fanout")
    ptr = os.path.join(base, "latest")
    rid = io.open(ptr, encoding="utf-8").read().strip() if os.path.isfile(ptr) else ""
    if not rid:
        rid = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))[-1]
    return os.path.join(base, rid)



def run(argv, cwd, expect=None, label="", want=""):
    """Run one engine command, log it verbatim, assert its exit code and (optionally) its output."""
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr.strip() else "")
    line = "$ " + " ".join(os.path.basename(argv[0]) if a == sys.executable else a for a in argv[1:])
    transcript.append("%s\n  rc=%d%s" % (line, p.returncode, (" " + label) if label else ""))
    for l in out.strip().splitlines()[:14]:
        transcript.append("  | " + l[:180])
    if expect is not None and p.returncode != expect:
        raise SystemExit("DEMO FAIL %s: exit %d, wanted %s\n%s"
                         % (label or line, p.returncode, expect, out[:600]))
    if want and want not in out:
        raise SystemExit("DEMO FAIL %s: output lacks %r\n%s" % (label or line, want, out[:600]))
    return p.returncode, out


def deliverable(proj, rel, tid):
    """Give an owned path real bytes: the mock double writes a stub, the gate needs substance."""
    p = os.path.join(proj, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if rel.endswith(".py"):
        io.open(p, "w", encoding="utf-8", newline="\n").write(
            'VALUE = %r\n\n\ndef read():\n    return VALUE\n' % tid)
    else:
        io.open(p, "w", encoding="utf-8", newline="\n").write(
            "# %s\n\nWritten by worker %s for the demo run.\n" % (rel, tid))
    return p


def shot(proj, out_dir, name, port):
    """Photograph the live board. Silent pass when no Chrome/Edge is installed."""
    rc, _ = run(SNAP + ["--port", str(port), "--out", os.path.join(out_dir, name),
                        "--scale", "2", "--window", "1440x1180", "--budget", "6000", "--min", "20000"],
                proj, label="(screenshot)")
    return rc == 0


def main():
    ap = argparse.ArgumentParser(description="deterministic fan-out demo with board screenshots")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "demo"), help="where to write the run + images")
    ap.add_argument("--keep", action="store_true", help="keep the project tree instead of cleaning it")
    ap.add_argument("--no-shots", action="store_true", help="skip Chrome/Edge screenshots")
    ap.add_argument("--stats", default="",
                    help="also copy the run metadata to this path; docs/demo-stats.json is a committed "
                         "artifact measured on one box, so it is refreshed only when asked for")
    a = ap.parse_args()
    t0 = time.time()

    proj = tempfile.mkdtemp(prefix="fanout-demo-")
    out_dir = os.path.abspath(a.out)
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    for d in ("src", "docs", "tests"):
        os.makedirs(os.path.join(proj, d), exist_ok=True)
    io.open(os.path.join(proj, "brief.md"), "w", encoding="utf-8", newline="\n").write(
        "# brief\n\nFive planned units, three waves, disjoint ownership. Each worker writes one\n"
        "file and a 6-field handoff. Gates: parse the file, or assert it is non-empty.\n")

    # ---- 1. init + tasks + plan -------------------------------------------------------------
    run(FAN + ["init", "--name", "demo", "--kind", "code", "--max-parallel", "3"], proj, 0, "init")
    run(FAN + ["brief", "--file", "brief.md", "--root", proj], proj, 0, "fill the run brief", want="BRIEF")
    for tid, title, owns, deps, accept, verify, kind in TASKS:
        run(FAN + ["task", "--id", tid, "--title", title, "--kind", kind, "--owns", owns,
                   "--deps", deps, "--accept", accept, "--verify", verify], proj, 0, "task " + tid)
    # the split the engine itself reported, not a number typed into a caption
    _rc, plan_out = run(FAN + ["plan"], proj, 0, "waves")
    plan = re.search(r"tasks=(?P<tasks>\d+) waves=(?P<waves>\d+) maxParallel=(?P<maxParallel>\d+)",
                plan_out or "")
    run(FAN + ["next"], proj, 0, "ready")

    # ---- 2. the ownership gate: a second claim on src/store.py is refused -------------------
    run(FAN + ["task", "--id", COLLIDE[0], "--title", COLLIDE[1], "--owns", COLLIDE[2],
               "--deps", COLLIDE[3], "--accept", COLLIDE[4], "--verify", COLLIDE[5]],
        proj, 0, "collision task added")
    _rc, collide_out = run(FAN + ["plan"], proj, 1, "COLLISION expected", want="COLLISION")
    clash = re.search(r"COLLISION: (\w+) owns (\S+)\s+(\w+) owns", collide_out or "")
    transcript.append("  => the split is refused: two owners for one file, so no dispatch happens")
    run(FAN + ["mark", "--task", COLLIDE[0], "--status", "blocked",
               "--reason", "ownership collision with T01 (plan refuses it)"], proj, 0, "park the collision")

    # ---- 3. board up, wave 0 in flight -------------------------------------------------------
    rc, up = run(WATCH + ["up", "--root", proj], proj, 0, "board up")
    port = next((int(x) for x in (up or "").replace("/", " ").replace(":", " ").split()
                 if x.isdigit() and len(x) >= 4), 0)
    if port:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/state" % port, timeout=10) as r:
            payload = r.read().decode("utf-8", "replace")
        home = os.path.expanduser("~").replace("\\", "/")
        transcript.append("  => /api/state still names the user home: %s"
                          % ("YES - refusing to publish this" if home in payload else "no (FANOUT_ANON=1)"))
        if home in payload:
            raise SystemExit("DEMO FAIL the board would publish a username: %s" % home)

    board = []
    if port and not a.no_shots:
        board.append(("board-ready.png", shot(proj, out_dir, "board-ready.png", port)))

    for tid, _t, _o, _d, _ac, _v, _k in TASKS[:3]:
        run(FAN + ["dispatch", "--task", tid, "--out", os.path.join(proj, ".fanout", "prompts", tid + ".txt")],
            proj, 0, "prompt " + tid)
        run(HOSTS + ["launch", "--task", tid, "--host", "mock", "--root", proj], proj, 0, "launch " + tid)
        run(HOSTS + ["reap", "--task", tid, "--root", proj], proj, 0, "reap " + tid)
    if port and not a.no_shots:      # three workers in flight, two units still waiting on deps
        board.append(("board-wave0.png", shot(proj, out_dir, "board-wave0.png", port)))
    for tid, _t, owns, _d, _ac, _v, _k in TASKS:
        deliverable(proj, owns, tid)
    for tid in ("T01", "T02", "T03"):
        run(FAN + ["done", "--task", tid, "--root", proj], proj, 0, "close " + tid, want="verify=pass")
    run(FAN + ["fold", "--wave", "0", "--done-only", "--root", proj], proj, 0, "fold wave 0",
        want="RE-VERIFIED BEFORE FOLD")

    # ---- 4. the close gate: a red --verify cannot be recorded as a green close ---------------
    run(FAN + ["task", "--id", FAILER[0], "--title", FAILER[1], "--owns", FAILER[2],
               "--accept", FAILER[4], "--verify", FAILER[5]], proj, 0, "add a red-gate task")
    deliverable(proj, FAILER[2], FAILER[0])
    run(FAN + ["dispatch", "--task", FAILER[0], "--root", proj], proj, 0, "dispatch")
    run(HOSTS + ["launch", "--task", FAILER[0], "--host", "mock", "--root", proj], proj, 0, "launch")
    run(HOSTS + ["reap", "--task", FAILER[0], "--root", proj], proj, 0, "reap")
    deliverable(proj, FAILER[2], FAILER[0])
    _rc, red_out = run(FAN + ["done", "--task", FAILER[0], "--root", proj], proj, 0,
                       "close attempt", want="verify=fail")
    red = re.search(r"TASK=(?P<TASK>\w+) status=(?P<status>\w+) handoff=(?P<handoff>\d+)B "
                r"verify=(?P<verify>\w+)", red_out or "")
    transcript.append("  => the worker said DONE, the gate said otherwise: status=partial, verify=fail")
    run(FAN + ["fail", "--task", FAILER[0], "--reason", "acceptance gate exited 1: src/broken.py never imports"],
        proj, 0, "mark failed")

    # ---- 5. waves 1-2, then the DRIFT gate ---------------------------------------------------
    for tid in ("T04", "T05"):
        run(FAN + ["dispatch", "--task", tid, "--root", proj], proj, 0, "dispatch " + tid)
        run(HOSTS + ["launch", "--task", tid, "--host", "mock", "--root", proj], proj, 0, "launch " + tid)
        run(HOSTS + ["reap", "--task", tid, "--root", proj], proj, 0, "reap " + tid)
        deliverable(proj, dict((x[0], x[2]) for x in TASKS)[tid], tid)
        run(FAN + ["done", "--task", tid, "--root", proj], proj, 0, "close " + tid, want="verify=pass")
    fold_md = os.path.join(state_dir(proj), "FOLD.md")
    if not os.path.isfile(fold_md):
        raise SystemExit("DEMO FAIL no FOLD.md at %s - the drift probe would prove nothing" % fold_md)
    have = io.open(fold_md, encoding="utf-8").read()
    os.remove(os.path.join(proj, "docs", "index.md"))          # the deliverable vanishes after its close
    _rc, drift_out = run(FAN + ["fold", "--root", proj], proj, 1, "DRIFT expected", want="DRIFT")
    drift = re.findall(r"^\s+(\w+): verify (\w+)->(\w+)", drift_out or "", re.M)
    now = io.open(fold_md, encoding="utf-8").read() if os.path.isfile(fold_md) else ""
    transcript.append("  => FOLD.md left untouched by the refused fold: %s" % ("yes" if now == have else "NO"))
    if now != have:
        raise SystemExit("DEMO FAIL the refused fold still rewrote FOLD.md")
    if port and not a.no_shots:      # the board shows the demoted close while the fold is refused
        board.append(("board-drift.png", shot(proj, out_dir, "board-drift.png", port)))
    deliverable(proj, "docs/index.md", "T05")
    # the refusal is not undone by fixing the tree: the close that lied is re-taken, then folded
    run(FAN + ["done", "--task", "T05", "--root", proj], proj, 0, "re-close T05", want="verify=pass")
    run(FAN + ["fold", "--root", proj], proj, 0, "fold clean", want="RE-VERIFIED BEFORE FOLD")
    run(FAN + ["doctor", "--root", proj], proj, 0, "doctor")
    run(FAN + ["sessions", "--root", proj], proj, 0, "sessions")
    run(FAN + ["archive-args", "--root", proj], proj, 0, "archive batches")
    if port:
        if not a.no_shots:
            board.append(("board-final.png", shot(proj, out_dir, "board-final.png", port)))
        run(WATCH + ["down", "--root", proj], proj, None, "board down")

    # ---- 6. hand the artifacts over ----------------------------------------------------------
    d = state_dir(proj)
    for f in ("run.json", "FOLD.md", "log.jsonl", "monitor.jsonl"):
        s = os.path.join(d, f)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(out_dir, f.replace("run.json", "demo-run.json")))
    io.open(os.path.join(out_dir, "transcript.txt"), "w", encoding="utf-8", newline="\n").write(
        "\n".join(transcript) + "\n")
    st = json.loads(io.open(os.path.join(d, "run.json"), encoding="utf-8").read())
    counts = {}
    waves = {}
    for x in st["tasks"]:
        counts[x["status"]] = counts.get(x["status"], 0) + 1
        waves.setdefault(x.get("wave", -1), []).append(x["id"])
    # The README's "why" section and the four board captions in docs/board-run.png quote byte
    # counts, so they are measured here off the same run instead of being typed into a doc. Every
    # figure below is a length of a file the engine wrote in this directory, not an estimate.
    hbytes = []
    for tid in sorted(x["id"] for x in st["tasks"]):
        p = os.path.join(d, "handoff", tid + ".md")
        if os.path.isfile(p):
            hbytes.append(os.path.getsize(p))
    fold_path = os.path.join(out_dir, "FOLD.md")
    fold_bytes = os.path.getsize(fold_path) if os.path.isfile(fold_path) else 0
    log_path = os.path.join(out_dir, "log.jsonl")
    real = [k for k in waves if k >= 0]
    # docs/board-run.png and the README's "why" section are built from these keys. They come from
    # the engine's own stdout (the PLAN / COLLISION / done / DRIFT lines this run already asserted
    # on) and from the lengths of files the engine wrote here, so a caption cannot drift away from
    # the frame it is printed under. A format change fails the assert below instead of quietly
    # publishing a blank number.
    caps = {"plan": plan.groupdict() if plan else {},
            "collision": dict(zip(("a", "file", "b"), clash.groups())) if clash else {},
            "red_gate": red.groupdict() if red else {},
            "drift": [d[0] for d in drift], "drift_transitions": ["%s %s->%s" % d for d in drift],
            "in_flight": len(TASKS[:3])}
    silent = [k for k, v in sorted(caps.items()) if not v]
    if silent:
        raise SystemExit("DEMO FAIL the engine never printed what the captions cite: %s" % ", ".join(silent))
    meta = {"seconds": round(time.time() - t0, 2), "tasks": len(st["tasks"]), "statuses": counts,
            "waves": [waves[k] for k in sorted(waves)], "shots": dict(board),
            "gates": ["plan COLLISION exit 1", "done verify=fail demotes to partial",
                      "fold DRIFT exit 1, FOLD.md untouched"],
            "host": "mock", "model_calls": 0, "log_lines": len(transcript),
            # structural counts: exact across platforms, so check_repo may compare them verbatim
            "units": len(TASKS), "planned_waves": len(real),
            "unplanned": len(waves.get(-1, [])), "max_parallel": st.get("maxParallel"),
            "dispatched": sum(1 for x in st["tasks"] if x.get("sent") or x["status"] != "ready"),
            # byte figures: measured on Windows, so check_repo gates these as bounds, not equality
            "fold_bytes": fold_bytes, "log_bytes": os.path.getsize(log_path) if os.path.isfile(log_path) else 0,
            "handoff_files": len(hbytes), "handoff_max": max(hbytes, default=0),
            "handoff_avg": round(sum(hbytes) / len(hbytes)) if hbytes else 0,
            "fold_per_task": round(fold_bytes / len(st["tasks"])) if st["tasks"] else 0,
            "captions": caps}
    io.open(os.path.join(out_dir, "demo-meta.json"), "w", encoding="utf-8", newline="\n").write(
        json.dumps(meta, indent=1, sort_keys=True) + "\n")
    # The committed mirror of that metadata — the file the README's figures are audited against.
    # It is opt-in on purpose: CI runs this demo on Linux to prove the loop, and a byte-for-byte
    # different measurement (FOLD.md carries paths, so the runner's shorter ones make it 3,696 B
    # against 3,899 B here, and the same loop took 4.9 s there against 35 s) must not rewrite the artifact
    # the docs are gated on. Refresh it deliberately: `python tools/demo.py --stats docs/demo-stats.json`.
    stats_out = os.path.abspath(a.stats) if a.stats else ""
    if stats_out:
        io.open(stats_out, "w", encoding="utf-8", newline="\n").write(
            json.dumps(meta, indent=1, sort_keys=True) + "\n")
        print("DEMO stats=%s" % os.path.relpath(stats_out, ROOT).replace("\\", "/"))
    if not a.keep:
        shutil.rmtree(proj, ignore_errors=True)
    shots = ", ".join("%s=%s" % (n, "ok" if ok else "skipped") for n, ok in board) or "none (no browser or --no-shots)"
    print("DEMO rc=0 secs=%.1f out=%s project=%s" % (time.time() - t0, out_dir, proj if a.keep else "cleaned"))
    print("DEMO images=%s" % shots)
    print("DEMO statuses=%s lines=%d gates=overlap-refused,red-gate-refused,drift-refused host=mock model=none"
          % (",".join("%s=%d" % kv for kv in sorted(counts.items())), len(transcript)))
    # the byte figures the README's "why" section quotes, printed so a refresh can be eyeballed
    # against docs/demo-stats.json instead of being trusted
    print("DEMO bytes fold=%d per_task=%d handoff(avg/max)=%d/%d over %d files log=%d stats=%s"
          % (fold_bytes, meta["fold_per_task"], meta["handoff_avg"], meta["handoff_max"],
             meta["handoff_files"], meta["log_bytes"], stats_out or "out/demo only (--stats to commit)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
