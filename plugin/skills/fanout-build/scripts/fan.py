#!/usr/bin/env python3
"""fan.py - deterministic state machine for fan-out builds.

Splits one large app-build into independent temporary Qoder chat sessions, keeps
every byte of their work on disk, and folds a compact digest back into the main
conversation so the main context window never holds the children's code.

Stdlib only. Every subcommand prints short, parseable lines for an agent.

  init        create a run  (.fanout/<id>/ under the project root)
  brief       store / show the shared contract every child must obey
  task        register one unit of work (deps, owned paths, verify cmd)
  plan        topological waves + ownership-collision gate (exit 1 on a collision)
  next        ready tasks for the next dispatch, capped by max-parallel
  dispatch    print the exact child prompt for one task
  sent        record the sessionId returned by create_chat_session
  done|fail|block  close out a task (done validates its handoff file)
  fold        the only thing the main chat reads: per-task digest -> FOLD.md
  sessions    list recorded session ids (for archive)
  foldmd|status|doctor|runs|selftest

No network, no chat APIs: session lifecycle calls belong to the agent's tools.
"""

import argparse
import contextlib
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

# Windows consoles start on cp1252 and `-I` (the documented way to run both scripts) ignores
# PYTHONUTF8, so printing a handoff that holds one em-dash raised UnicodeEncodeError *after* the
# deliverable was already written: `fold` exited 1 on a green run. Replace-on-error keeps the
# exit code meaning the verdict, and stdout readable enough to act on.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - a redirected/absent stream is not a failure
        pass

PROTO_VERSION = 2  # v2: child prompt carries the board-report rule
WATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watch.py")
HANDOFF_FIELDS = ("STATUS", "SUMMARY", "FILES", "VERIFY", "NOTES", "ANSWER")
MAX_PROMPT_BYTES = 39000  # create_chat_session caps prompt at 40000 chars

CHILD_PROTOCOL = """You are worker {tid} in a fan-out run (kind: {kind}). One task, no more.

READ FIRST (both files, they are your whole contract):
  brief:  {brief}
  spec:   {spec}

HARD RULES
1. Work only inside {root}. Write only what you own ({owns}); other workers run
   concurrently on the same tree. If a file outside your ownership must change, DO NOT
   touch it - put the exact edit under NOTES in your handoff.
2. Create no conversations, no teams, no subagents. Do the work yourself.
3. Keep your own chat output short: no pasted file dumps, no long summaries. The
   orchestrator reads your handoff file, not your transcript.
4. Ask nothing in chat. Unclear requirement -> pick the safest reading, record the
   assumption under NOTES.
5. Report to the orchestrator's board with this exact command, three times: right after you read
   the brief (`--kind ack`), whenever you ship something (`--kind turn`), and last thing before you
   stop (`--kind report`, your handoff SUMMARY line). It only paints the board — it cannot approve,
   close or gate anything — and skipping it is what makes a live worker look idle.
   python -I {watch} emit --root {root} --run {run} --task {tid} --kind ack --text "<one line>"
6. Finish by writing this exact absolute path, plain text, these line prefixes:
   handoff: {handoff}
   STATUS: done | partial | blocked
   SUMMARY: at most 2 lines - what exists now{fields}
   VERIFY: command you ran => pass|fail + one-line result (or "n/a")
   NOTES: interface or contract changes, assumptions, and FOLLOWUP: items for the integrator
   A handoff without a STATUS line means the task did not happen.

ACCEPTANCE: {accept}
VERIFY: run exactly this from {root} and paste its summary line under the handoff's VERIFY field.
  {verify}
"""

FIELD_LINES = {
    "code": "\n   FILES: absolute paths created or changed, comma separated",
    "doc": "\n   FILES: absolute paths of the sections you wrote\n   ANSWER: <=5 lines - what a reader gets from them",
    "research": "\n   FILES: absolute path of any notes file, or \"none\"\n   ANSWER: verdict | confidence high|med|low | the number or fact that matters | sources as owner/repo:file:line or URL | what would change this",
    "data": "\n   FILES: absolute paths of the outputs you wrote\n   ANSWER: rows|columns|dropped and why, in <=3 lines",
    "answer": "\n   FILES: \"none\"\n   ANSWER: the verdict itself, <=8 lines, in the field order the brief demands",
}

BRIEF_TEMPLATE = """# Build brief - shared contract for every worker

## Project
Name: {name}
Root: {root}
Purpose: <one line>

## Stack and versions
<runtime, framework, key libs with pinned versions - the exact thing workers must not guess>

## Layout
<directory map workers must follow, plus the files that are frozen / integrator-owned>

## Conventions
<naming, error handling, logging, test layout, formatting/lint command>

## Interfaces
<signatures / schemas crossing task boundaries: function names, arg types, return shape,
 REST routes and payload JSON, DB table names, component props, env var names>

## Do not
<paths no worker may edit, commands that must not run, external services that must not be called>

## How to verify
<the command a worker runs to prove its own slice: test cmd, build cmd, smoke cmd>
"""

BRIEF_DOC = """# Brief - shared contract for every worker

## Deliverable
Name: {name}
Root: {root}
Purpose: <one line> (who reads it, in what medium, to do what)

## Shape
<file/section layout, heading levels, word budget per unit, voice and tense, glossary of
 fixed terms, citation style, what goes in a table vs prose>

## Sources of truth
<which input files each unit must read, precedence when they disagree, material that is out of scope>

## Interface between units
<cross-reference rules: anchor naming, numbering scheme, which unit owns the shared parts
 (intro, index, changelog), the one sentence each unit must open with>

## Do not
<files no worker may edit, claims no source supports, marketing filler, restructure of frozen sections>

## How to verify
<how a worker proves its unit is finished: link check, word count, render, lint command>
"""

BRIEF_RESEARCH = """# Brief - shared contract for every worker

## Question
Name: {name}
Root: {root}
Purpose: <one line - the decision this research feeds>

## Units
<what one worker answers, the exact fields it must return, depth bar per unit>

## Evidence rules
<what counts as a source, primary over secondary, minimum sources per claim, date floor,
 citation format, how to mark inference vs stated fact, never-accepted sources>

## Return shape
<the fields of ANSWER: verdict, confidence, key number, source list, what would change the answer>

## Do not
<no writes outside the out dir, no unverified numbers, no restating the brief back as a finding>

## How to verify
<how a worker falsifies its own finding: second independent source, reproduce a command,
 check a counter-case>
"""

BRIEF_DATA = """# Brief - shared contract for every worker

## Job
Name: {name}
Root: {root}
Purpose: <one line - dataset/migration/pipeline being produced>

## Schema
<column names, types, nullability, keys, units and timezone, encoding, naming rules>

## Inputs and outputs
<source files/tables, destination paths in the out dir, partition and file naming, row order>

## Rules
<dedupe key, conflict resolution, rounding, filtering thresholds, edge cases that must be kept>

## Do not
<input files are read-only; never mutate a source; no writes outside the out dir; no schema drift>

## How to verify
<row count vs source, null-rate ceiling, checksum, the assert script a worker must run>
"""

BRIEF_TEMPLATES = {"code": BRIEF_TEMPLATE, "doc": BRIEF_DOC, "research": BRIEF_RESEARCH,
                   "data": BRIEF_DATA, "answer": BRIEF_RESEARCH}


# ---------------------------------------------------------------- helpers

def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def die(msg):
    print("ERROR: " + msg)
    sys.exit(1)


def norm(p):
    if not p:
        return ""
    return p.replace("\\", "/").rstrip("/")


def rel_path(root, p):
    n = norm(p)
    r = norm(root)
    if n.lower().startswith(r.lower() + "/"):
        return n[len(r) + 1:]
    return n


def read_text(p, default=""):
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


def write_text(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def resolve_root(given):
    """--root wins; otherwise walk up from cwd to the folder holding .fanout."""
    if given:
        return os.path.abspath(given)
    d = os.getcwd()
    while True:
        if os.path.isdir(os.path.join(d, ".fanout")):
            return d
        up = os.path.dirname(d)
        if up == d:
            return os.getcwd()
        d = up


def run_dir(root, run):
    base = os.path.join(root, ".fanout")
    if not os.path.isdir(base):
        die("no .fanout under " + root + " - run: fan.py init --root " + root)
    if not run or run == "latest":
        latest = read_text(os.path.join(base, "latest")).strip()
        if not latest:
            cands = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))
            if not cands:
                die("no runs in " + base)
            latest = cands[-1]
        run = latest
    d = os.path.join(base, run)
    if not os.path.isdir(d):
        die("run not found: " + run + " (under " + base + ")")
    return d


def load(d):
    d = d.rstrip("/\\")
    state = os.path.join(d, "run.json")
    try:
        with open(state, "r", encoding="utf-8") as fh:
            st = json.load(fh)
    except OSError:
        root = os.path.dirname(os.path.dirname(d))
        die("run.json missing - rebuild with: fan.py init --root " + root)
    except json.JSONDecodeError as exc:
        die("run.json is corrupt: " + str(exc))
    st.setdefault("kind", "code")
    st.setdefault("outDir", "")
    st.setdefault("workspaceId", "")
    st.setdefault("model", "")
    st.setdefault("globalVerify", "")
    for t in st.get("tasks", []):
        t.setdefault("kind", st["kind"])
        t.setdefault("digest", "")
        t.setdefault("session", "")
        t.setdefault("archived", False)
    return st


def save(d, st):
    with open(os.path.join(d, "run.json"), "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, ensure_ascii=False)


def log(d, msg):
    with open(os.path.join(d, "log.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": now(), "m": msg}, ensure_ascii=False) + "\n")


def task(st, tid):
    for t in st["tasks"]:
        if t["id"].lower() == tid.lower():
            return t
    return None


def clip(text, n=300):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n - 1] + "…"


def sess_title(st, t):
    """Short session title for a worker: task id + a few words of what it does."""
    tid = t["id"]
    title = re.sub(r"\s+", " ", (t.get("title") or "")).strip()
    if not title or title == tid:
        return tid
    short = "%s %s" % (tid, title)
    if len(short) <= 34:
        return short
    cut = short[:34].rsplit(" ", 1)[0].rstrip(" ,+/&-.")
    return cut if len(cut) >= len(tid) + 3 else short[:34]



# ---------------------------------------------------------------- handoff parse

def parse_handoff(path):
    raw = read_text(path)
    if not raw.strip():
        return None
    lines = raw.splitlines()
    out = {"_raw": raw, "_bytes": len(raw.encode("utf-8"))}
    cur = None
    for ln in lines:
        m = re.match(r"^\s*[-*#]*\s*([A-Z][A-Z_]+)\s*[:=]\s*(.*)$", ln)
        if m and m.group(1) in HANDOFF_FIELDS:
            cur = m.group(1)
            out[cur] = m.group(2).strip()
        elif cur and ln.strip():
            prev = out.get(cur, "")
            out[cur] = (prev + "\n" + ln.strip()) if prev else ln.strip()
    if "STATUS" not in out:
        return None
    files = []
    for seg in re.split(r"[,\n]", out.get("FILES", "")):
        seg = seg.strip().strip("`").strip(",")
        if seg:
            files.append(seg)
    out["FILES_LIST"] = files
    out["STATUS_NORM"] = out["STATUS"].strip().lower().split()[0] if out["STATUS"].strip() else ""
    return out


# ---------------------------------------------------------------- commands

def cmd_init(a):
    root = os.path.abspath(a.root)
    if not os.path.isdir(root):
        die("root does not exist: " + root)
    base = os.path.join(root, ".fanout")
    probe = os.path.join(base, ".probe")
    try:
        os.makedirs(base, exist_ok=True)
        write_text(probe, "ok")
        os.remove(probe)
    except OSError as exc:
        die("cannot write .fanout under " + root + ": " + str(exc))
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "-", (a.name or os.path.basename(root)).lower()).strip("-") or "run"
    run = stamp + "-" + slug
    d = os.path.join(base, run)
    for sub in ("tasks", "handoff"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    st = {
        "version": PROTO_VERSION, "run": run, "root": root, "created": now(),
        "name": a.name or os.path.basename(root), "maxParallel": a.max_parallel,
        "kind": a.kind, "outDir": os.path.abspath(os.path.join(root, a.out_dir)) if a.out_dir else "",
        "workspaceId": a.workspace_id or "", "model": a.model or "",
        "globalVerify": a.verify or "", "tasks": [],
    }
    save(d, st)
    with open(os.path.join(base, "latest"), "w", encoding="utf-8") as fh:
        fh.write(run)
    if st["outDir"]:
        os.makedirs(st["outDir"], exist_ok=True)
    if not a.no_brief:
        write_text(os.path.join(d, "brief.md"),
                   BRIEF_TEMPLATES[a.kind].format(name=st["name"], root=norm(root)))
    log(d, "init kind=%s root=%s" % (a.kind, root))
    print("RUN=" + run)
    print("KIND=" + a.kind)
    print("DIR=" + norm(d))
    print("BRIEF=" + norm(os.path.join(d, "brief.md")))
    print("NEXT: fill brief.md, then fan.py task --id T01 ...")


def cmd_brief(a):
    d = run_dir(a.root, a.run)
    p = os.path.join(d, "brief.md")
    if a.show:
        txt = read_text(p)
        if not txt:
            die("no brief.md in " + d)
        print(txt if len(txt) <= 20000 else txt[:20000] + "\n…[truncated]")
        return
    if a.file:
        txt = read_text(os.path.abspath(a.file))
        if not txt.strip():
            die("brief file is empty: " + a.file)
    elif a.text:
        txt = a.text
    else:
        die("brief needs --file PATH, --text STRING or --show")
    write_text(p, txt if txt.endswith("\n") else txt + "\n")
    save_placeholder_guard(d)
    print("BRIEF=" + norm(p))
    print("BYTES=" + str(len(txt.encode("utf-8"))))
    left = [l for l in ("<one line>", "<runtime", "<directory map") if l in txt]
    if left:
        print("WARN: brief still has %d placeholder line(s) from the template" % len(left))


def save_placeholder_guard(d):
    pass


def cmd_task(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    tid = a.id.strip()
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,23}$", tid):
        die("task id must be [A-Za-z0-9._-]{1,24}: " + tid)
    if task(st, tid) and not a.force:
        die("task exists: " + tid + " (use --force to replace)")
    if a.spec_file:
        spec = read_text(os.path.abspath(a.spec_file))
        if not spec.strip():
            die("spec file empty: " + a.spec_file)
    elif a.spec:
        spec = a.spec
    else:
        spec = ""
    if spec:
        specname = "tasks/" + tid + ".md"
        write_text(os.path.join(d, "tasks", tid + ".md"), spec if spec.endswith("\n") else spec + "\n")
    else:
        specname = ""
        print("WARN: no --spec/--spec-file; the child prompt will point at a missing file")
    if a.spec and len(a.spec.encode("utf-8")) > MAX_PROMPT_BYTES:
        die("inline spec exceeds %d bytes - use --spec-file" % MAX_PROMPT_BYTES)
    deps = [x.strip() for x in (a.deps or "").split(",") if x.strip()]
    owns_src = ",".join([x for x in (a.owns, a.writes) if x])
    owns = [rel_path(st["root"], x.strip()) for x in owns_src.split(",") if x.strip()]
    kind = a.kind or st["kind"]
    if a.deliverable:
        rel = rel_path(st["root"], os.path.join(st["outDir"] or "out", a.deliverable.strip()))
        if rel not in owns:
            owns.append(rel)
    if kind != "answer" and not owns:
        print("WARN: %s has no --owns/--writes/--deliverable; the worker decides where its output lands" % tid)
    t = {
        "id": tid, "title": a.title or tid, "deps": deps, "owns": owns, "kind": kind,
        "spec": specname, "accept": a.accept or "", "verify": a.verify or st["globalVerify"],
        "status": "ready", "session": "", "handoff": "handoff/" + tid + ".md",
        "digest": "", "wave": -1, "updated": now(),
    }
    if task(st, tid):
        st["tasks"] = [t if x["id"] == tid else x for x in st["tasks"]]
    else:
        st["tasks"].append(t)
    bad = [x for x in deps if not task(st, x)]
    save(d, st)
    log(d, "task %s kind=%s deps=%s owns=%s" % (tid, kind, deps, owns))
    print("TASK=%s status=ready kind=%s owns=%d deps=%d" % (tid, kind, len(owns), len(deps)))
    if bad:
        print("WARN: unknown deps (add them before plan): " + ",".join(bad))


def waves(st):
    """Return (list_of_waves, cycle_ids). A task joins the wave after all its deps."""
    ids = [t["id"] for t in st["tasks"]]
    known = set(ids)
    deps = {t["id"]: [d for d in t["deps"] if d in known and d != t["id"]] for t in st["tasks"]}
    depth = {}
    cyc = set()
    color = {i: 0 for i in ids}  # 0 white, 1 grey, 2 black

    def visit(tid, stack):
        if color[tid] == 2:
            return depth[tid]
        if color[tid] == 1:
            for x in stack[stack.index(tid):] if tid in stack else [tid]:
                cyc.add(x)
            return 0
        color[tid] = 1
        best = 0
        for dep in deps[tid]:
            best = max(best, visit(dep, stack + [dep]) + 1)
        color[tid] = 2
        depth[tid] = best
        return best

    for tid in ids:
        visit(tid, [tid])
    mx = max(list(depth.values()) or [0])
    out = [[] for _ in range(mx + 1)]
    for tid in ids:
        out[depth.get(tid, 0)].append(tid)
    return out, cyc


def cmd_plan(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    if not st["tasks"]:
        die("no tasks registered")
    wv, cyc = waves(st)
    for i, w in enumerate(wv):
        for tid in w:
            task(st, tid)["wave"] = i
    if cyc:
        print("ERROR: dependency cycle through: " + ",".join(sorted(cyc)))
        save(d, st)
        sys.exit(1)
    # ownership collisions: two workers claiming one path is not a valid split, so it exits 1
    # the same way a cycle does. SKILL.md and README both promise "refuses overlapping ownership".
    claims = [(t["id"], p) for t in st["tasks"] for p in t["owns"]]
    coll = []
    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            (ai, ap), (bi, bp) = claims[i], claims[j]
            if ai == bi:
                continue
            if ap == bp or ap.startswith(bp + "/") or bp.startswith(ap + "/"):
                coll.append((ai, ap, bi, bp))
    for ai, ap, bi, bp in coll:
        print("COLLISION: %s owns %s  %s owns %s" % (ai, ap, bi, bp))
    missing = [t["id"] for t in st["tasks"] if t["spec"] and not os.path.isfile(os.path.join(d, t["spec"]))]
    print("PLAN run=%s tasks=%d waves=%d maxParallel=%d" % (st["run"], len(st["tasks"]), len(wv), st["maxParallel"]))
    for i, w in enumerate(wv):
        print("  W%d: %s" % (i, " ".join(w)))
    for t in st["tasks"]:
        flag = "" if t["accept"] else " [no --accept]"
        print("  %s %s deps=%s%s" % (t["id"], clip(t["title"], 60), ",".join(t["deps"]) or "-", flag))
    if missing:
        print("WARN: spec file missing for " + ",".join(missing))
    save(d, st)
    if coll:
        print("ERROR: %d ownership collision(s): no two workers may own the same path" % len(coll))
        sys.exit(1)


def inflight(st):
    return [t for t in st["tasks"] if t["status"] in ("dispatched", "running", "attention")]


def cmd_next(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    donedeps = {t["id"] for t in st["tasks"] if t["status"] in ("done", "partial")}
    ready = [t for t in st["tasks"] if t["status"] == "ready" and all(x in donedeps for x in t["deps"])]
    slots = max(0, st["maxParallel"] - len(inflight(st)))
    cap = min(slots, a.limit)
    print("READY=%d INFLIGHT=%d SLOTS=%d" % (len(ready), len(inflight(st)), slots))
    for t in ready[:max(cap, 0)]:
        print("  %s %s" % (t["id"], clip(t["title"], 60)))
    for t in ready[max(cap, 0):]:
        print("  queued %s (over maxParallel=%d) -> fan.py scale --max-parallel %d"
              % (t["id"], st["maxParallel"], len(inflight(st)) + len(ready)))
    if not ready:
        pend = [t["id"] + ":" + t["status"] for t in st["tasks"] if t["status"] != "done"]
        print("NONE READY " + clip(" ".join(pend), 300))


def cmd_scale(a):
    """Change the concurrent worker budget mid-run, after the problem turns out bigger than planned."""
    d = run_dir(a.root, a.run)
    st = load(d)
    old = st["maxParallel"]
    if a.max_parallel < 1:
        die("max-parallel must be >= 1")
    st["maxParallel"] = a.max_parallel
    save(d, st)
    donedeps = {t["id"] for t in st["tasks"] if t["status"] in ("done", "partial")}
    ready = [t for t in st["tasks"] if t["status"] == "ready" and all(x in donedeps for x in t["deps"])]
    fly = len(inflight(st))
    slots = max(0, a.max_parallel - fly)
    log(d, "scale maxParallel %d->%d %s" % (old, a.max_parallel, clip(a.why or "", 120)))
    print("MAX_PARALLEL=%d (was %d) inflight=%d slots=%d ready=%d dispatchable_now=%d"
          % (a.max_parallel, old, fly, slots, len(ready), min(slots, len(ready))))
    if a.max_parallel > old:
        print("each extra worker is a full conversation on the user's quota; wave count does not change")
    if slots < len(ready):
        print("still held back: %d task(s) - scale again or let a slot free with fold/done" % (len(ready) - slots))


def cmd_dispatch(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    t = task(st, a.task)
    if not t:
        die("no such task: " + a.task)
    if t["status"] not in ("ready", "blocked", "failed"):
        print("NOTE: status is already " + t["status"])
    brief = norm(os.path.join(d, "brief.md"))
    spec = norm(os.path.join(d, *(t["spec"].replace("\\", "/").split("/")))) if t["spec"] else "(no spec file - put the whole task in this prompt)"
    handoff = norm(os.path.join(d, "handoff", t["id"] + ".md"))
    kind = t.get("kind", st["kind"])
    owns_txt = ", ".join(t["owns"]) or ("nothing - your deliverable is the ANSWER field" if kind == "answer" else "see spec")
    prompt = CHILD_PROTOCOL.format(
        tid=t["id"], kind=kind, brief=brief, spec=spec, owns=owns_txt, fields=FIELD_LINES.get(kind, FIELD_LINES["code"]),
        root=norm(st["root"]), handoff=handoff, accept=t["accept"] or "spec's own criteria",
        watch=norm(WATCH), run=os.path.basename(d),
        verify=t.get("verify") or st.get("globalVerify") or "(none recorded)")
    if st.get("outDir"):
        prompt = prompt.replace("READ FIRST", "Deliverables go under: %s\n\nREAD FIRST" % norm(st["outDir"]), 1)
    if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
        die("prompt exceeds the create_chat_session limit; shrink the protocol text")
    if a.out:
        write_text(os.path.abspath(a.out), prompt)
        print("WROTE=" + norm(a.out))
    else:
        print("---- child prompt for %s (%d bytes) ----" % (t["id"], len(prompt.encode("utf-8"))))
        print(prompt)
    print("---- tool call ----")
    args = {"prompt": "<text above>", "title": sess_title(st, t), "callbackMode": "supervise"}
    if st.get("workspaceId"):
        args["workspaceId"] = st["workspaceId"]
    if st.get("model"):
        args["model"] = st["model"]
    print(json.dumps({"tool": "mcp__builtin__create_chat_session", "arguments": args}, ensure_ascii=False, indent=1))
    if read_text(brief).find("<one line>") >= 0:
        print("WARN: brief.md still has template placeholders - workers will invent the contract")


def cmd_sent(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    t = task(st, a.task)
    if not t:
        die("no such task: " + a.task)
    t["session"] = a.session.strip()
    t["status"] = "dispatched"
    t["updated"] = now()
    save(d, st)
    log(d, "sent %s session=%s" % (t["id"], t["session"]))
    print("TASK=%s status=dispatched session=%s" % (t["id"], t["session"]))


ENV_PREFIX = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)=(?:"([^"]*)"|([^"\s]+))([ \t]+)')


def split_env(cmd):
    """Lift a leading POSIX ``VAR=value`` list out of a gate command.

    ``subprocess.run(shell=True)`` on Windows is ``cmd.exe``, where ``NO_PROXY="*" python -m pytest``
    is not a command at all: it exits 1 with no output, so a green suite reads as a red gate. The
    prefix is applied as an env overlay instead, which works under every shell.
    """
    env, rest = dict(os.environ), cmd
    for _ in range(8):                       # bounded: a pathological line cannot spin here
        m = ENV_PREFIX.match(rest)
        if not m:
            break
        env[m.group(1)] = m.group(2) if m.group(2) is not None else m.group(3)
        rest = rest[m.end():]
    return env, rest


def run_verify(cmd, cwd, timeout=600):
    if not cmd:
        return ("skipped", "")
    env, rest = split_env(cmd)
    try:
        p = subprocess.run(rest, shell=True, cwd=cwd, timeout=timeout, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        tail = ((p.stdout or "") + "\n" + (p.stderr or "")).strip().splitlines()[-3:]
        return ("pass" if p.returncode == 0 else "fail"), " | ".join(clip(x, 120) for x in tail)
    except subprocess.TimeoutExpired:
        return "timeout", cmd + " >%ds" % timeout
    except OSError as exc:
        return "error", str(exc)


def files_fp(paths):
    """Cheap fingerprint of a deliverable set: path:mtime:size. Not a content hash."""
    out = []
    for p in paths or []:
        try:
            s = os.stat(p)
            out.append("%s:%d:%d" % (p.replace("\\", "/"), int(s.st_mtime), s.st_size))
        except OSError:
            out.append(p.replace("\\", "/") + ":missing")
    return "|".join(out)


def make_digest(t, st, h, vstat, vtail):
    """One digest line, built from the same fields by `done` and by the fold's re-verify, so
    the verify token and the captured tail can never describe two different runs."""
    kind = t.get("kind", st["kind"])
    if kind in ("answer", "research"):
        return "%s | %s | verify=%s | answer=%dch" % (
            h.get("STATUS_NORM", "?"), clip(h.get("SUMMARY", ""), 160), vstat,
            len(h.get("ANSWER", "")))
    return "%s | %s | verify=%s %s | files=%d" % (
        h.get("STATUS_NORM", "?"), clip(h.get("SUMMARY", ""), 200), vstat,
        (vtail or "")[:120], len(h.get("FILES_LIST") or []))


def cmd_done(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    t = task(st, a.task)
    if not t:
        die("no such task: " + a.task)
    hp = os.path.join(d, "handoff", t["id"] + ".md")
    h = parse_handoff(hp)
    if h is None:
        print("BLOCKED: no parseable handoff at " + norm(hp))
        print("         needs a STATUS: line - read_chat_session the worker or mark it failed")
        sys.exit(1)
    vstat, vtail = ("skipped", "")
    if a.verify or t["verify"]:
        vstat, vtail = run_verify(a.verify or t["verify"], st["root"], a.timeout)
    t["status"] = "done" if h["STATUS_NORM"] == "done" else ("partial" if h["STATUS_NORM"] == "partial" else "blocked")
    if vstat in ("fail", "timeout", "error") and t["status"] == "done":
        t["status"] = "partial"
    t["digest"] = make_digest(t, st, h, vstat, vtail)
    t["verify_state"] = vstat
    t["verified_at"] = now()
    t["fp"] = files_fp(h["FILES_LIST"])
    t["updated"] = now()
    save(d, st)
    log(d, "done %s status=%s verify=%s" % (t["id"], t["status"], vstat))
    print("TASK=%s status=%s handoff=%dB verify=%s" % (t["id"], t["status"], h["_bytes"], vstat))
    for line in re.split(r"\n", h.get("NOTES", ""))[:20]:
        if "FOLLOWUP" in line.upper():
            print("  " + clip(line, 240))


def cmd_mark(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    t = task(st, a.task)
    if not t:
        die("no such task: " + a.task)
    t["status"] = a.status
    t["updated"] = now()
    if a.reason:
        t["digest"] = clip(a.reason, 400)
    if a.session:
        t["session"] = a.session
    save(d, st)
    log(d, "mark %s %s %s" % (t["id"], a.status, a.reason or ""))
    print("TASK=%s status=%s" % (t["id"], a.status))


def cmd_fold(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    wv, _ = waves(st)
    order = [tid for w in wv for tid in w]
    counts = {}
    lines = ["FOLD run=%s root=%s tasks=%d" % (st["run"], norm(st["root"]), len(st["tasks"]))]
    follow = []
    drift = []
    moved_ok = []
    reverified = 0
    if not getattr(a, "skip_reverify", False):
        # A green `done` is a claim about a past moment. Re-run the gate before the digest
        # reaches the main chat, otherwise a deliverable edited after close folds as if it
        # still passed. Refuse only on the case that lies: was green, is not green now.
        for tid in order:
            t = task(st, tid)
            if t["status"] not in ("done", "partial") or not t["verify"]:
                continue
            if a.wave is not None and t["wave"] != a.wave:
                continue
            h = parse_handoff(os.path.join(d, "handoff", t["id"] + ".md")) or {}
            old, new = t.get("fp", ""), files_fp(h.get("FILES_LIST"))
            vs, vt = run_verify(t["verify"], st["root"], getattr(a, "timeout", 600))
            reverified += 1
            # A close that predates fingerprinting has no recorded state: "unrecorded" turns
            # an absent baseline into a visible flip instead of absorbing it into `was`.
            was = t.get("verify_state") or "unrecorded"
            nofp = not old and bool(new)
            moved = bool(old) and new != old
            when = t.get("verified_at") or "close"
            if vs != "pass" and (was in ("pass", "unrecorded") or moved):
                drift.append("%s: verify %s->%s (%s) :: %s" % (
                    t["id"], was, vs,
                    "no fingerprint at close" if nofp
                    else "deliverable changed since %s" % when if moved
                    else "was closed green", vt[:140]))
            elif moved or nofp:
                moved_ok.append("%s: %s, re-verify %s :: %s" % (
                    t["id"],
                    "closed without a fingerprint" if nofp
                    else "deliverable changed since %s" % when, vs, vt[:120]))
            t["verify_state"] = vs
            t["verified_at"] = now()
            t["fp"] = new
            if vs in ("fail", "timeout", "error") and t["status"] == "done":
                t["status"] = "partial"
            t["digest"] = make_digest(t, st, h, vs, vt)
        save(d, st)
        if drift and not getattr(a, "allow_drift", False):
            print("DRIFT: %d task(s) were green at close and are not green now:" % len(drift))
            for x in drift:
                print("  " + x)
            log(d, "fold refused drift=%d" % len(drift))
            print("FOLD REFUSED: fix or re-dispatch, then re-run fold with --allow-drift")
            sys.exit(1)
    for tid in order:
        t = task(st, tid)
        counts[t["status"]] = counts.get(t["status"], 0) + 1
        if a.wave is not None and t["wave"] != a.wave:
            continue
        if a.done_only and t["status"] not in ("done", "partial", "blocked", "failed"):
            continue
        lines.append("%s [%s] %s" % (t["id"], t["status"], t["digest"] or "(no handoff yet)"))
        hp = os.path.join(d, "handoff", t["id"] + ".md")
        h = parse_handoff(hp)
        if h:
            kind = t.get("kind", st["kind"])
            for key in ("SUMMARY", "FILES", "ANSWER", "VERIFY", "NOTES"):
                if not h.get(key):
                    continue
                if key == "ANSWER" and kind in ("answer", "research"):
                    rows = [x for x in h[key].splitlines() if x.strip()]
                    for r in rows[:a.answer_lines]:
                        lines.append("   | " + clip(r, a.max_line))
                    if len(rows) > a.answer_lines:
                        lines.append("   | …%d more lines in %s" % (len(rows) - a.answer_lines, rel_path(st["root"], os.path.join(d, "handoff", t["id"] + ".md"))))
                    continue
                budget = a.max_line
                if kind in ("answer", "research") and key == "SUMMARY":
                    budget = 160
                lines.append("   %s: %s" % (key, clip(h[key], budget)))
            for seg in re.split(r"\n", h.get("NOTES", "")):
                if "FOLLOWUP" in seg.upper():
                    follow.append("%s %s" % (tid, clip(seg.replace("FOLLOWUP:", "").strip(), 200)))
        if t["status"] in ("failed", "blocked") and t["digest"] and t["digest"] not in "\n".join(lines):
            lines.append("   REASON: " + t["digest"])
    if not getattr(a, "skip_reverify", False):
        lines.append("RE-VERIFIED BEFORE FOLD: %d task(s) re-ran their gate at %s" % (reverified, now()))
    if drift:
        lines.append("RE-VERIFIED BEFORE FOLD: %d task(s) were green at close and are not green now" % len(drift))
        lines.extend("   DRIFT: " + x for x in drift)
    if moved_ok:
        lines.append("MOVED AFTER CLOSE: %d task(s) changed after their green close" % len(moved_ok))
        lines.extend("   MOVED: " + x for x in moved_ok)
    lines.append("COUNTS: " + " ".join("%s=%d" % kv for kv in sorted(counts.items())))
    if follow:
        lines.append("INTEGRATION FOLLOWUPS:")
        lines.extend("   " + x for x in follow)
    gv = a.verify or st.get("globalVerify")
    if gv and not a.skip_global_verify:
        vs, vt = run_verify(gv, st["root"], a.timeout)
        lines.append("GLOBAL VERIFY: %s => %s %s" % (gv, vs, vt[:200]))
    if a.waves:
        lines.append("WAVES: " + " ".join("W%d:%s" % (i, ",".join(w)) for i, w in enumerate(wv)))
    out = "\n".join(lines) + "\n"
    fp = os.path.join(d, "FOLD.md")
    if a.out:
        fp = os.path.abspath(a.out)
    write_text(fp, out)
    print(out if len(out) <= 24000 else out[:24000] + "\n…[truncated, full text in FOLD.md]")
    print("FOLD=" + norm(fp))
    print("BYTES=" + str(len(out.encode("utf-8"))))
    log(d, "fold bytes=%d" % len(out.encode("utf-8")))


def cmd_sessions(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    ids = [t for t in st["tasks"] if t["session"]]
    if a.done_only:
        ids = [t for t in ids if t["status"] in ("done", "partial", "failed", "blocked")]
    print("SESSIONS=%d" % len(ids))
    for t in ids:
        print("  %s %s %s | %s" % (t["session"], t["id"], t["status"], sess_title(st, t)))


def cmd_rename_args(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    n = 0
    for t in st["tasks"]:
        if not t["session"]:
            continue
        n += 1
        print(json.dumps({"tool": "mcp__builtin__rename_chat_session",
                          "arguments": {"sessionId": t["session"], "title": sess_title(st, t)}},
                         ensure_ascii=False))
    if not n:
        print("NO SESSIONS RECORDED - call `sent --task <id> --session <id>` after each create")
    log(d, "rename-args n=%d" % n)


def cmd_archive_args(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    ids = []
    for t in st["tasks"]:
        if not t["session"]:
            continue
        if a.include_running or t["status"] != "dispatched":
            ids.append(t["session"])
    ids = list(dict.fromkeys(ids))
    if not ids:
        print("NOTHING TO ARCHIVE")
        return
    batch = a.batch
    n = 0
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        n += 1
        print("---- call %d (%d sessions) ----" % (n, len(chunk)))
        print(json.dumps({"tool": "mcp__qoder-settings__manage_app_setting",
                          "arguments": {"action": "invoke", "key": "chat.sessions",
                                        "operation": "archive", "params": {"sessionIds": chunk}}},
                         ensure_ascii=False, indent=1))
    for t in st["tasks"]:
        if t["session"] in ids:
            t["archived"] = True
    save(d, st)
    log(d, "archive-args n=%d" % len(ids))
    print("TOTAL=%d Permanent delete is human-only: Settings > Archived > delete results" % len(ids))


def cmd_status(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    counts = {}
    for t in st["tasks"]:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    print("RUN=%s root=%s tasks=%d parallel=%d" % (st["run"], norm(st["root"]), len(st["tasks"]), st["maxParallel"]))
    print("STATE " + " ".join("%s=%d" % kv for kv in sorted(counts.items())))
    for t in st["tasks"]:
        print("  %-10s %-10s %-22s %s" % (t["id"], t["status"], (t["session"][:8] or "-"), clip(t["title"], 50)))
    open_items = [t["id"] for t in st["tasks"] if t["status"] not in ("done", "partial")]
    print("OPEN=" + (",".join(open_items) if open_items else "none"))


def cmd_runs(a):
    base = os.path.join(os.path.abspath(a.root), ".fanout")
    if not os.path.isdir(base):
        print("NO_RUNS under " + norm(base))
        return
    for d in sorted(os.listdir(base)):
        p = os.path.join(base, d, "run.json")
        if os.path.isfile(p):
            st = load(os.path.join(base, d))
            counts = {}
            for t in st["tasks"]:
                counts[t["status"]] = counts.get(t["status"], 0) + 1
            print("%-32s tasks=%d %s" % (d, len(st["tasks"]), " ".join("%s=%d" % kv for kv in sorted(counts.items()))))


def cmd_doctor(a):
    d = run_dir(a.root, a.run)
    st = load(d)
    fails = warns = 0

    def chk(ok, msg, hard=False):
        nonlocal fails, warns
        if ok:
            return
        if hard:
            fails += 1
            print("FAIL " + msg)
        else:
            warns += 1
            print("WARN " + msg)

    chk(sys.version_info >= (3, 9), "python 3.9+ required", True)
    chk(os.access(d, os.W_OK), "run dir not writable", True)
    brief = read_text(os.path.join(d, "brief.md"))
    chk(bool(brief.strip()), "brief.md is empty", True)
    chk("<one line>" not in brief, "brief.md still holds the template placeholders")
    chk(len(brief.encode("utf-8")) < 60000, "brief.md is %dKB; children each load it" % (len(brief.encode("utf-8")) // 1024))
    ids = {t["id"] for t in st["tasks"]}
    for t in st["tasks"]:
        chk(not t["deps"] or all(x in ids for x in t["deps"]), "%s has unknown deps" % t["id"], True)
        if t["spec"]:
            chk(os.path.isfile(os.path.join(d, t["spec"])), "%s spec file missing" % t["id"], True)
        # `blocked` only owes a handoff once a worker actually ran. A unit the orchestrator parks
        # before dispatch (a collision `plan` refused, a dep that never freed) has no handoff by
        # construction, and failing the run for it hides the real problem.
        if t["status"] in ("done", "partial") or (t["status"] == "blocked" and t["session"]):
            h = parse_handoff(os.path.join(d, "handoff", t["id"] + ".md"))
            chk(h is not None, "%s closed without a parseable handoff" % t["id"], True)
            if h:
                kind = t.get("kind", st["kind"])
                if kind in ("answer", "research"):
                    chk(bool(h.get("ANSWER")), "%s (%s) closed with no ANSWER field" % (t["id"], kind), True)
                else:
                    chk(bool(h.get("FILES_LIST")), "%s handoff has no FILES" % t["id"], True)
                for f in h["FILES_LIST"][:20]:
                    if f.startswith(("C:", "D:", "/", "\\\\")):
                        chk(os.path.exists(f.replace("/", os.sep)), "%s handoff claims missing file %s" % (t["id"], rel_path(st["root"], f)))
                if t.get("verify_state") == "pass" and t.get("fp"):
                    chk(files_fp(h["FILES_LIST"]) == t["fp"],
                        "%s is a stale green: deliverable changed after its pass at %s" % (t["id"], t.get("verified_at") or "close"))
        if t["status"] == "dispatched" and not t["session"]:
            chk(False, "%s dispatched with no sessionId" % t["id"])
    stray = [f for f in os.listdir(os.path.join(d, "handoff")) if f.endswith(".md")
             and os.path.splitext(f)[0] not in ids]
    if stray:
        chk(False, "handoff files with no matching task: " + ",".join(stray[:6]))
    wv, cyc = waves(st)
    chk(not cyc, "dependency cycle: " + ",".join(sorted(cyc)), True)
    owned = {}
    for t in st["tasks"]:
        for p in t["owns"]:
            if p in owned and owned[p] != t["id"]:
                chk(False, "path owned twice: %s (%s,%s)" % (p, owned[p], t["id"]))
            owned[p] = t["id"]
    if a.live:
        print("LIVE check is the agent's job: list_chat_sessions, then read_chat_session per open sessionId")
    print("DOCTOR fail=%d warn=%d run=%s" % (fails, warns, st["run"]))
    sys.exit(1 if fails else 0)


# ---------------------------------------------------------------- selftest

def cmd_selftest(a):
    ok = fail = 0

    def check(cond, label):
        nonlocal ok, fail
        if cond:
            ok += 1
        else:
            fail += 1
            print("SELFTEST FAIL " + label)

    def runcap(fn):
        import contextlib as _cl
        import io as _io
        buf = _io.StringIO()
        code = 0
        try:
            with _cl.redirect_stdout(buf):
                fn()
        except SystemExit as exc:
            code = exc.code or 0
        return code, buf.getvalue()

    tmp = tempfile.mkdtemp(prefix="fan-selftest-")
    try:
        argv = ["init", "--root", tmp, "--name", "selftest-app"]
        ns = argparse.Namespace(root=tmp, name="selftest-app", max_parallel=3, workspace_id="",
                                model="", verify="", no_brief=False, kind="code", out_dir="")
        cmd_init(ns)
        d = run_dir(tmp, "latest")
        st = load(d)
        check(os.path.isfile(os.path.join(d, "brief.md")), "brief written")
        ns = argparse.Namespace(root=tmp, run="latest", file="", text="Stack: python 3.13, stdlib only.\nRoot: see above.\n", show=False)
        cmd_brief(ns)
        for tid, deps, owns in (("T01", "", "src/core.py"), ("T02", "T01", "src/api.py"), ("T03", "T01", "src/ui.py")):
            cmd_task(argparse.Namespace(root=tmp, run="latest", id=tid, title="task " + tid, deps=deps,
                                        owns=owns, writes="", deliverable="", kind="", spec="do " + tid, spec_file="",
                                        accept="tests green", verify="", force=False))
        cmd_plan(argparse.Namespace(root=tmp, run="latest"))
        st = load(d)
        check([t["wave"] for t in st["tasks"]] == [0, 1, 1], "waves 0,1,1")
        cmd_next(argparse.Namespace(root=tmp, run="latest", limit=5))
        cmd_dispatch(argparse.Namespace(root=tmp, run="latest", task="T01", out=os.path.join(d, "p1.txt")))
        p = read_text(os.path.join(d, "p1.txt"))
        check("STATUS:" in p and norm(d).split("/")[-1] in norm(p).replace("\\", "/"), "prompt carries handoff path")
        check("watch.py emit --root" in p.replace("\\", "/") and "--run " + norm(d).split("/")[-1] in p.replace("\\", "/"),
              "prompt carries board report (emit --root/--run/--task)")
        check(norm(os.path.join(d, "tasks", "T01.md")).replace("\\", "/") in p.replace("\\", "/"), "prompt carries spec path")
        cwd = os.getcwd()
        try:
            os.chdir(tmp)  # regression: a worker runs elsewhere, so prompt paths must be absolute
            cmd_dispatch(argparse.Namespace(root=resolve_root(""), run="latest", task="T01",
                                            out=os.path.join(d, "p2.txt")))
            p2 = read_text(os.path.join(d, "p2.txt"))
            check(re.search(r"brief:\s+([A-Za-z]:[\\/]|/)", p2) is not None, "prompt paths absolute with --root omitted")
            check(re.search(r"handoff:\s+([A-Za-z]:[\\/]|/)", p2) is not None, "handoff path absolute")
        finally:
            os.chdir(cwd)
        check(len(p.encode("utf-8")) < 2500, "prompt compact (%d B)" % len(p.encode("utf-8")))
        check(sess_title({"run": "r", "name": "demo"}, {"id": "T01", "title": "offline pytest suite for qcore"})
              == "T01 offline pytest suite for qcore", "session title is short and per-task")
        long_t = sess_title({"run": "r"}, {"id": "T01", "title": "docs/ARCHITECTURE.md + tools/doccheck.py gate"})
        check(len(long_t) <= 34 and "…" not in long_t, "session title short and ascii: %s" % long_t)
        check(long_t.startswith("T01 "), "session title keeps the task id first")
        check(long_t == long_t.strip() and "  " not in long_t, "session title has no stray whitespace: %r" % long_t)
        check(sess_title({"run": "r"}, {"id": "T01", "title": "T01"}) == "T01", "title falls back to the task id")
        for tid in ("T01", "T02", "T03"):
            cmd_sent(argparse.Namespace(root=tmp, run="latest", task=tid, session="sess-" + tid))
            fpath = os.path.join(tmp, "src", tid + ".py")
            write_text(fpath, "x = 1\n")
            write_text(os.path.join(d, "handoff", tid + ".md"),
                       "STATUS: done\nSUMMARY: built %s\nFILES: %s\nVERIFY: python -c 'print(1)' => pass\nNOTES: FOLLOWUP: wire %s into main\n" % (tid, fpath, tid))
            cmd_done(argparse.Namespace(root=tmp, run="latest", task=tid, verify="", timeout=30))
        st = load(d)
        check(all(t["status"] == "done" for t in st["tasks"]), "all done")
        cmd_fold(argparse.Namespace(root=tmp, run="latest", wave=None, done_only=False, max_line=300,
                                    out="", verify="", skip_global_verify=True, timeout=60, waves=True, answer_lines=40))
        fold = read_text(os.path.join(d, "FOLD.md"))
        check("INTEGRATION FOLLOWUPS" in fold and "COUNTS: done=3" in fold, "fold content")
        # ---- stale-green guard: live incident 2026-12-28, source edited after a green close
        gate = os.path.join(tmp, "gate.py")
        write_text(gate, "import os, sys\n"
                         "p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src', 'D.py')\n"
                         "sys.exit(0 if 'ok' in open(p, encoding='utf-8').read() else 1)\n")
        dpath = os.path.join(tmp, "src", "D.py")
        cmd_task(argparse.Namespace(root=tmp, run="latest", id="T05", title="drift probe", deps="",
                                    owns="src/D.py", writes="", deliverable="", kind="code",
                                    spec="write D", spec_file="", accept="gate green",
                                    verify="python gate.py", force=False))
        write_text(dpath, "ok\n")
        cmd_sent(argparse.Namespace(root=tmp, run="latest", task="T05", session="sess-T05"))
        write_text(os.path.join(d, "handoff", "T05.md"),
                   "STATUS: done\nSUMMARY: D.py written\nFILES: %s\nVERIFY: python gate.py => pass\n" % dpath)
        cmd_done(argparse.Namespace(root=tmp, run="latest", task="T05", verify="", timeout=30))
        st = load(d)
        check(task(st, "T05")["verify_state"] == "pass" and task(st, "T05")["fp"], "done stores verify_state + fp")
        write_text(dpath, "rotted\n")  # another session edits the deliverable after the worker closed
        rc, out = runcap(lambda: cmd_doctor(argparse.Namespace(root=tmp, run="latest", live=False)))
        check("stale green" in out, "doctor warns a stale green close")
        ns_fold = argparse.Namespace(root=tmp, run="latest", wave=None, done_only=False, max_line=300,
                                     out="", verify="", skip_global_verify=True, timeout=60, waves=False,
                                     answer_lines=40, allow_drift=False, skip_reverify=False)
        rc, out = runcap(lambda: cmd_fold(ns_fold))
        check(rc == 1 and "DRIFT" in out, "fold refuses to digest a stale green")
        check("DRIFT" not in read_text(os.path.join(d, "FOLD.md")), "refused fold leaves FOLD.md untouched")
        st = load(d)
        check(task(st, "T05")["status"] == "partial" and task(st, "T05")["verify_state"] == "fail",
              "re-verify demotes the task and records the flip")
        write_text(dpath, "ok\n")  # restored: fingerprint moves again, verify flips back to pass
        ns_fold.allow_drift = True
        rc2, _ = runcap(lambda: cmd_fold(ns_fold))
        fold2 = read_text(os.path.join(d, "FOLD.md"))
        check(rc2 == 0 and "RE-VERIFIED BEFORE FOLD" in fold2 and "COUNTS:" in fold2,
              "--allow-drift folds with the drift recorded")
        tline = [x for x in fold2.splitlines() if x.startswith("T05 [")]
        check(len(tline) == 1 and "verify=pass" in tline[0] and "rotted" not in tline[0],
              "digest is rebuilt whole: token and tail describe the same run")
        check("MOVED AFTER CLOSE" in fold2, "benign post-close edit is reported, not refused")
        # ---- a close with no recorded state must not absorb a red re-verify
        ns_fold.allow_drift = False
        st = load(d)
        task(st, "T05").pop("fp", None)
        task(st, "T05").pop("verify_state", None)
        save(d, st)
        write_text(dpath, "rotted\n")
        rc4, out4 = runcap(lambda: cmd_fold(ns_fold))
        check(rc4 == 1 and "no fingerprint at close" in out4,
              "missing baseline + red re-verify still refuses (unrecorded != pass)")
        write_text(dpath, "ok\n")
        ns_fold.allow_drift = True
        runcap(lambda: cmd_fold(ns_fold))
        ns_fold.allow_drift = False
        ns_skip = argparse.Namespace(**dict(vars(ns_fold), allow_drift=False, skip_reverify=True))
        rc3, _ = runcap(lambda: cmd_fold(ns_skip))
        check(rc3 == 0, "--skip-reverify is the escape hatch")
        # ---- growth mid-run: the problem turns out bigger than the plan
        for nid, letter in (("T06", "G"), ("T07", "H")):
            cmd_task(argparse.Namespace(root=tmp, run="latest", id=nid, title="late unit " + nid, deps="",
                                        owns="src/" + letter + ".py", writes="", deliverable="", kind="code",
                                        spec="write late", spec_file="", accept="gate green",
                                        verify="", force=False))
        rcs, outs = runcap(lambda: cmd_scale(argparse.Namespace(root=tmp, run="latest", max_parallel=1, why="squeeze")))
        check(rcs == 0 and "MAX_PARALLEL=1 (was 3)" in outs, "scale changes the budget mid-run")
        rcn, outn = runcap(lambda: cmd_next(argparse.Namespace(root=tmp, run="latest", limit=8)))
        check("T06" in outn and "queued T07" in outn and "-> fan.py scale" in outn,
              "overflow names the remedy instead of only refusing")
        rcb, _ = runcap(lambda: cmd_scale(argparse.Namespace(root=tmp, run="latest", max_parallel=0, why="")))
        check(rcb != 0, "scale refuses a zero budget")
        _, outs6 = runcap(lambda: cmd_scale(argparse.Namespace(root=tmp, run="latest", max_parallel=6, why="late units")))
        check("dispatchable_now=2" in outs6, "scale reports how many late units can go right now")
        for nid, letter in (("T06", "G"), ("T07", "H")):
            fpath = os.path.join(tmp, "src", letter + ".py")
            cmd_sent(argparse.Namespace(root=tmp, run="latest", task=nid, session="sess-" + nid))
            write_text(fpath, "x = 1\n")
            write_text(os.path.join(d, "handoff", nid + ".md"),
                       "STATUS: done\nSUMMARY: late %s\nFILES: %s\nVERIFY: python -c 'print(1)' => pass\n" % (nid, fpath))
            cmd_done(argparse.Namespace(root=tmp, run="latest", task=nid, verify="", timeout=30))
        st = load(d)
        check(all(task(st, x)["status"] == "done" for x in ("T06", "T07")), "late units close like planned ones")
        cmd_scale(argparse.Namespace(root=tmp, run="latest", max_parallel=3, why="restore"))
        cmd_archive_args(argparse.Namespace(root=tmp, run="latest", batch=50, include_running=False))
        st = load(d)
        check(all(t.get("archived") for t in st["tasks"]), "archive marked")
        cmd_status(argparse.Namespace(root=tmp, run="latest"))
        rc = 0
        try:
            cmd_doctor(argparse.Namespace(root=tmp, run="latest", live=False))
        except SystemExit as e:
            rc = e.code or 0
        check(rc == 0, "doctor clean")
        # A unit parked before dispatch owes no handoff; the same unit parked *after* a worker ran
        # does. Both directions, on a throwaway task removed again so the checks below see a clean run.
        cmd_task(argparse.Namespace(root=tmp, run="latest", id="T09", title="parked", deps="",
                                    owns="src/parked.py", writes="", deliverable="", kind="",
                                    spec="", spec_file="", accept="", verify="", force=False))
        cmd_mark(argparse.Namespace(root=tmp, run="latest", task="T09", status="blocked",
                                    reason="plan refused its ownership", session="", force=False))
        rc, out = runcap(lambda: cmd_doctor(argparse.Namespace(root=tmp, run="latest", live=False)))
        check(rc == 0 and "T09" not in out, "a task parked before dispatch does not fail doctor")
        st = load(d)
        for x in st["tasks"]:
            if x["id"] == "T09":
                x["session"] = "sess-T09"
        save(d, st)
        rc, out = runcap(lambda: cmd_doctor(argparse.Namespace(root=tmp, run="latest", live=False)))
        check(rc == 1 and "T09 closed without a parseable handoff" in out,
              "a blocked task that did run still owes a handoff")
        st = load(d)
        st["tasks"] = [x for x in st["tasks"] if x["id"] != "T09"]
        save(d, st)
        # corruption guard
        write_text(os.path.join(d, "handoff", "T02.md"), "no status line here\n")
        st = load(d)
        st["tasks"] = [dict(t, status="running") if t["id"] == "T02" else t for t in st["tasks"]]
        save(d, st)
        rc = 0
        try:
            cmd_done(argparse.Namespace(root=tmp, run="latest", task="T02", verify="", timeout=30))
        except SystemExit as e:
            rc = e.code or 0
        check(rc == 1, "unparseable handoff blocks done")
        # ownership collision + archive batching + cycle detection
        import contextlib
        import io
        buf = io.StringIO()
        coll_rc = 0
        try:
            with contextlib.redirect_stdout(buf):
                cmd_task(argparse.Namespace(root=tmp, run="latest", id="T04", title="dup owner", deps="",
                                            owns="src/core.py", writes="", deliverable="", kind="", spec="x", spec_file="",
                                            accept="", verify="", force=False))
                cmd_sent(argparse.Namespace(root=tmp, run="latest", task="T04", session="sess-T04"))
                cmd_plan(argparse.Namespace(root=tmp, run="latest"))
        except SystemExit as e:
            coll_rc = e.code or 0
        got = buf.getvalue()
        # the collision refusal aborts the block above, so the archive call gets its own
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            cmd_archive_args(argparse.Namespace(root=tmp, run="latest", batch=2, include_running=True))
        got += buf2.getvalue()
        check("COLLISION: T01 owns src/core.py  T04 owns src/core.py" in got.replace("\\", "/"), "collision reported")
        check(coll_rc == 1, "plan exits 1 on a collision (the docs promise a refusal)")
        batchpart = got[got.index("---- call"):]
        ids_emitted = re.findall(r"sess-T\d+", batchpart)
        uniq = len(set(ids_emitted))
        check(uniq >= 5 and len(ids_emitted) == uniq and got.count("---- call ") == -(-uniq // 2),
              "archive dedupes %d ids into %d calls of <=2" % (uniq, got.count("---- call ")))
        buf = io.StringIO()
        rc = 0
        try:
            with contextlib.redirect_stdout(buf):
                cmd_task(argparse.Namespace(root=tmp, run="latest", id="T01", title="t01", deps="T04",
                                            owns="src/core.py", writes="", deliverable="", kind="", spec="x", spec_file="",
                                            accept="", verify="", force=True))
                cmd_task(argparse.Namespace(root=tmp, run="latest", id="T04", title="dup owner", deps="T01",
                                            owns="src/core.py", writes="", deliverable="", kind="", spec="x", spec_file="",
                                            accept="", verify="", force=True))
                cmd_plan(argparse.Namespace(root=tmp, run="latest"))
        except SystemExit as e:
            rc = e.code or 0
        check(rc == 1 and "cycle" in buf.getvalue(), "cycle detected and plan refused")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_next(argparse.Namespace(root=tmp, run="latest", limit=99))
        check("READY=" in buf.getvalue(), "next still answers when blocked")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # non-code kinds: doc/research/answer run on the same machinery
    tmp2 = tempfile.mkdtemp(prefix="fan-selftest-doc-")
    try:
        cmd_init(argparse.Namespace(root=tmp2, name="handbook", max_parallel=3, workspace_id="",
                                    model="", verify="", no_brief=False, kind="doc", out_dir="out"))
        d2 = run_dir(tmp2, "latest")
        st2 = load(d2)
        b2 = read_text(os.path.join(d2, "brief.md"))
        check("## Shape" in b2 and "## Deliverable" in b2, "doc brief template")
        check("Purpose: <one line>" in b2, "doc brief has placeholders for the doctor guard")
        cmd_brief(argparse.Namespace(root=tmp2, run="latest", file="", text="Voice: present tense. One H2 per unit.\n", show=False))
        cmd_task(argparse.Namespace(root=tmp2, run="latest", id="D01", title="intro chapter", deps="",
                                    owns="", writes="", deliverable="01-intro.md", kind="doc",
                                    spec="write the intro", spec_file="", accept="<=400 words", verify="", force=False))
        st2 = load(d2)
        check(any(x.startswith("out/") for x in st2["tasks"][0]["owns"]), "deliverable registered as owned path")
        cmd_sent(argparse.Namespace(root=tmp2, run="latest", task="D01", session="sess-D01"))
        write_text(os.path.join(tmp2, "out", "01-intro.md"), "# Intro\n")
        write_text(os.path.join(d2, "handoff", "D01.md"),
                   "STATUS: done\nSUMMARY: intro drafted\nFILES: %s\nANSWER: reader knows the product\nVERIFY: n/a\nNOTES: none\n"
                   % norm(os.path.join(tmp2, "out", "01-intro.md")))
        cmd_done(argparse.Namespace(root=tmp2, run="latest", task="D01", verify="", timeout=30))
        check(load(d2)["tasks"][0]["status"] == "done", "doc task closes on a file deliverable")
        cmd_task(argparse.Namespace(root=tmp2, run="latest", id="D02", title="verdict", deps="",
                                    owns="", writes="", deliverable="", kind="answer",
                                    spec="is the schema 3NF?", spec_file="", accept="yes/no + reason", verify="", force=False))
        cmd_sent(argparse.Namespace(root=tmp2, run="latest", task="D02", session="sess-D02"))
        cmd_dispatch(argparse.Namespace(root=tmp2, run="latest", task="D02", out=os.path.join(d2, "p3.txt")))
        p3 = read_text(os.path.join(d2, "p3.txt"))
        check("ANSWER:" in p3 and "out/" in p3.replace("\\", "/"), "answer prompt carries ANSWER field and out dir")
        check("(kind: answer)" in p3, "prompt states the kind")
        write_text(os.path.join(d2, "handoff", "D02.md"),
                   "STATUS: done\nSUMMARY: reviewed\nFILES: none\nANSWER: yes | high | every non-key column depends on the key\nVERIFY: n/a\nNOTES: none\n")
        cmd_done(argparse.Namespace(root=tmp2, run="latest", task="D02", verify="", timeout=30))
        st2 = load(d2)
        dg = st2["tasks"][1]["digest"]
        check(st2["tasks"][1]["status"] == "done" and "answer=" in dg and "every non-key" not in dg,
              "answer digest is a pointer, not a duplicate of the verdict")
        cmd_fold(argparse.Namespace(root=tmp2, run="latest", wave=None, done_only=True, max_line=300,
                                    out="", verify="", skip_global_verify=True, timeout=60, waves=False, answer_lines=40))
        f2 = read_text(os.path.join(d2, "FOLD.md"))
        check("| yes | high" in f2, "fold prints the answer verdict verbatim")
        check(f2.count("every non-key") == 1, "verdict appears exactly once in the fold")
        check(f2.count("| yes | high") == 1, "answer verdict not duplicated")
        check("ANSWER: reader knows the product" in f2, "doc kind still labels ANSWER inline")
        rc = 0
        try:
            cmd_doctor(argparse.Namespace(root=tmp2, run="latest", live=False))
        except SystemExit as e:
            rc = e.code or 0
        check(rc == 0, "doctor clean for doc+answer run")
        write_text(os.path.join(d2, "handoff", "D02.md"), "STATUS: done\nSUMMARY: reviewed\nFILES: none\nNOTES: none\n")
        st2 = load(d2)
        st2["tasks"] = [dict(t, status="ready") if t["id"] == "D02" else t for t in st2["tasks"]]
        save(d2, st2)
        cmd_done(argparse.Namespace(root=tmp2, run="latest", task="D02", verify="", timeout=30))
        rc = 0
        try:
            cmd_doctor(argparse.Namespace(root=tmp2, run="latest", live=False))
        except SystemExit as e:
            rc = e.code or 0
        check(rc == 1, "answer task without ANSWER fails doctor")
        # -- gate-command env prefixes (Windows cmd.exe has no ``VAR=value cmd`` syntax) --
        env, rest = split_env('NO_PROXY="*" python -X utf8 -m pytest -q tests/test_a.py')
        check(env["NO_PROXY"] == "*", "quoted env prefix lifted")
        check(rest == "python -X utf8 -m pytest -q tests/test_a.py", "quoted prefix stripped from cmd")
        env, rest = split_env("NO_PROXY=* PATH_ONLY=1 python x")
        check(env["NO_PROXY"] == "*" and env["PATH_ONLY"] == "1", "unquoted multi-var prefix lifted")
        check(rest == "python x", "both prefix tokens consumed")
        env, rest = split_env("python -m pytest -q")
        check(rest == "python -m pytest -q", "bare command untouched")
        check(split_env('A=1 B=2 C=3 D=4 E=5 F=6 G=7 H=8 I=9 python x')[1].startswith("I=9"),
              "prefix lift is bounded at eight tokens")
        vstat, vtail = run_verify('SELFCHECK_MARK="lit" python -c "import os,sys;'
                                  'sys.exit(0 if os.environ.get(\'SELFCHECK_MARK\')==\'lit\' else 1)"',
                                  os.getcwd(), timeout=60)
        check(vstat == "pass", "run_verify applies the env overlay (got %s %s)" % (vstat, vtail))
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)
    print("SELFTEST pass=%d fail=%d" % (ok, fail))
    sys.exit(1 if fail else 0)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(prog="fan.py", description="fan-out build state machine")
    sp = ap.add_subparsers(dest="cmd", required=True)

    def common(p, run=True):
        p.add_argument("--root", default="", help="project root; defaults to the folder holding .fanout")
        if run:
            p.add_argument("--run", default="latest")

    p = sp.add_parser("init"); common(p, run=False)
    p.add_argument("--name", default=""); p.add_argument("--max-parallel", type=int, default=4)
    p.add_argument("--kind", default="code", choices=sorted(BRIEF_TEMPLATES))
    p.add_argument("--out-dir", default="")
    p.add_argument("--workspace-id", default=""); p.add_argument("--model", default="")
    p.add_argument("--verify", default=""); p.add_argument("--no-brief", action="store_true")
    p.set_defaults(fn=cmd_init)

    p = sp.add_parser("brief"); common(p)
    p.add_argument("--file", default=""); p.add_argument("--text", default=""); p.add_argument("--show", action="store_true")
    p.set_defaults(fn=cmd_brief)

    p = sp.add_parser("task"); common(p)
    p.add_argument("--id", required=True); p.add_argument("--title", default="")
    p.add_argument("--deps", default=""); p.add_argument("--owns", default="")
    p.add_argument("--spec", default=""); p.add_argument("--spec-file", default="")
    p.add_argument("--accept", default=""); p.add_argument("--verify", default="")
    p.add_argument("--writes", default="", help="alias for --owns")
    p.add_argument("--deliverable", default="", help="file name to create under --out-dir")
    p.add_argument("--kind", default="", choices=sorted(BRIEF_TEMPLATES))
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_task)

    p = sp.add_parser("plan"); common(p); p.set_defaults(fn=cmd_plan)
    p = sp.add_parser("next"); common(p); p.add_argument("--limit", type=int, default=8); p.set_defaults(fn=cmd_next)
    p = sp.add_parser("dispatch"); common(p); p.add_argument("--task", required=True); p.add_argument("--out", default="")
    p.set_defaults(fn=cmd_dispatch)
    p = sp.add_parser("sent"); common(p); p.add_argument("--task", required=True); p.add_argument("--session", required=True)
    p.set_defaults(fn=cmd_sent)

    p = sp.add_parser("done"); common(p); p.add_argument("--task", required=True)
    p.add_argument("--verify", default=""); p.add_argument("--timeout", type=int, default=600)
    p.set_defaults(fn=cmd_done)

    p = sp.add_parser("mark"); common(p); p.add_argument("--task", required=True)
    p.add_argument("--status", required=True, choices=["ready", "dispatched", "running", "attention", "blocked", "failed", "done", "partial"])
    p.add_argument("--reason", default=""); p.add_argument("--session", default="")
    p.set_defaults(fn=cmd_mark)

    for alias, status in (("fail", "failed"), ("block", "blocked")):
        p = sp.add_parser(alias, help="shorthand for mark --status " + status)
        common(p)
        p.add_argument("--task", required=True)
        p.add_argument("--reason", default="")
        p.add_argument("--session", default="")
        p.set_defaults(fn=cmd_mark, status=status)

    p = sp.add_parser("fold"); common(p)
    p.add_argument("--wave", type=int, default=None); p.add_argument("--done-only", action="store_true")
    p.add_argument("--max-line", type=int, default=300); p.add_argument("--answer-lines", type=int, default=40)
    p.add_argument("--out", default="")
    p.add_argument("--verify", default=""); p.add_argument("--skip-global-verify", action="store_true")
    p.add_argument("--allow-drift", action="store_true"); p.add_argument("--skip-reverify", action="store_true")
    p.add_argument("--timeout", type=int, default=600); p.add_argument("--waves", action="store_true")
    p.set_defaults(fn=cmd_fold)

    p = sp.add_parser("sessions"); common(p); p.add_argument("--done-only", action="store_true"); p.set_defaults(fn=cmd_sessions)
    p = sp.add_parser("rename-args"); common(p); p.set_defaults(fn=cmd_rename_args)
    p = sp.add_parser("archive-args"); common(p); p.add_argument("--batch", type=int, default=50)
    p.add_argument("--include-running", action="store_true"); p.set_defaults(fn=cmd_archive_args)
    p = sp.add_parser("status"); common(p); p.set_defaults(fn=cmd_status)
    p = sp.add_parser("runs"); common(p, run=False); p.set_defaults(fn=cmd_runs)
    p = sp.add_parser("doctor"); common(p); p.add_argument("--live", action="store_true"); p.set_defaults(fn=cmd_doctor)
    p = sp.add_parser("scale"); common(p)
    p.add_argument("--max-parallel", type=int, required=True)
    p.add_argument("--why", default="")
    p.set_defaults(fn=cmd_scale)
    p = sp.add_parser("selftest"); p.set_defaults(fn=cmd_selftest)

    a = ap.parse_args()
    if hasattr(a, "root"):
        a.root = resolve_root(a.root)
    a.fn(a)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(0)
