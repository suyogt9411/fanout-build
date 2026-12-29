#!/usr/bin/env python3
"""watch.py - live progress board for a fanout-build run, served on loopback.

The orchestrator reads this instead of opening sub-sessions. It merges what fan.py
already writes (.fanout/<run>/{run.json,log.jsonl,handoff/*.md,FOLD.md}) with the
reports the main chat pushes in (monitor.jsonl) and derives one progress number per
worker session, plus the exact call the run owes next.

    python -I "$SKILL_DIR/scripts/watch.py" up          [--root PROJ]   detached server, prints the URL
    python -I "$SKILL_DIR/scripts/watch.py" url         [--root PROJ]   URL if alive, exit 1 if not
    python -I "$SKILL_DIR/scripts/watch.py" state       [--root PROJ] [--json]   text board, no server
    python -I "$SKILL_DIR/scripts/watch.py" emit --task T04 --kind attention --text "worker asks about X"
    python -I "$SKILL_DIR/scripts/watch.py" serve       --port 8787     foreground server (operator use)
    python -I "$SKILL_DIR/scripts/watch.py" down        [--root PROJ]   stop the detached server

Read-only against run state: it never creates, sends to, reads, or archives sessions,
and writes only .fanout/<run>/monitor.{json,jsonl,log}.

Progress model (printed in the board footer so no number is magic):

    ready/blocked   0     not dispatched
    dispatched      8 -> 97   create_chat_session returned, worker has not acked
    running        35 -> 97   ramp = elapsed / p50(sent->closed of done tasks, else 600s)
    attention      55 -> 97   permission prompt or worker question; ramp held
    partial        85     closed with a red/missing verify gate
    done          100     fan.py done went green - the only source of a 100
    failed        100     terminal, rendered red

An in-flight worker never reports 100: closure is fan.py's claim, not a guess.
"""

import argparse
import datetime as dt
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Same cp1252 trap fan.py had: a worker line carrying an em-dash made `state`/`check` die in print()
# while the board data on disk was fine. `-I` ignores PYTHONUTF8, so the fix has to be in-process.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "monitor.html")
# the slot in monitor.html that `/` fills with a <script> carrying the first state payload
BOOT_SLOT = "<!--BOOT-->"
TS_FMT = "%Y-%m-%d %H:%M:%S"
DEF_PORT = 8787
WRITE_LIVE = 180.0   # an owned file touched inside this window means the worker is writing
PIDFILE, REPORTS, LOGFILE = "monitor.json", "monitor.jsonl", "monitor.log"

FLOOR = {
    "ready": 0, "blocked": 0, "dispatched": 8, "running": 35,
    "attention": 55, "partial": 85, "done": 100, "failed": 100,
}
ACTIVE = ("dispatched", "running", "attention")
UNFINISHED = ("ready", "blocked", "dispatched", "running", "attention", "failed")
ASKING = ("attention", "question", "blocker")
KINDS = ("note", "ack", "turn", "attention", "question", "blocker", "report", "verify", "shell")
# (regex, feed type, task-id group) for the log lines fan.py actually emits
EVENT_RE = [
    (re.compile(r"^init kind=(\S+)"), "init", None),
    (re.compile(r"^task (\S+) kind="), "task", 1),
    (re.compile(r"^sent (\S+) session=(\S+)"), "sent", 1),
    (re.compile(r"^done (\S+) status=(\S+) verify=(\S+)"), "done", 1),
    (re.compile(r"^mark (\S+) (\S+)"), "mark", 1),
    (re.compile(r"^scale maxParallel (\S+)"), "scale", None),
    (re.compile(r"^fold refused"), "drift", None),
    (re.compile(r"^fold bytes=(\d+)"), "fold", None),
    (re.compile(r"^archive-args n=(\d+)"), "archive", None),
    (re.compile(r"^rename-args n=(\d+)"), "rename", None),
]


def now_str(offset=0):
    return dt.datetime.fromtimestamp(time.time() + offset).strftime(TS_FMT)


def parse_ts(text):
    try:
        return dt.datetime.strptime(text, TS_FMT).timestamp()
    except (ValueError, TypeError):
        return None


def die(msg, code=1):
    print("ERROR: " + msg)
    sys.exit(code)


def resolve_root(given):
    """Walk up from cwd looking for .fanout, same rule fan.py uses."""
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


def run_dir(root, run):
    base = os.path.join(root, ".fanout")
    if not run or run == "latest":
        pointer = os.path.join(base, "latest")
        try:
            with open(pointer, "r", encoding="utf-8") as fh:
                run = fh.read().strip()
        except OSError:
            pass
        if not run:
            names = sorted(
                d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))
            ) if os.path.isdir(base) else []
            if not names:
                die("no .fanout runs under " + root)
            run = names[-1]
    return os.path.join(base, run), run


def load_json(path, tries=4):
    """fan.py rewrites run.json on every state change; a read can land mid-write."""
    last = None
    for _i in range(tries):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return None
        except json.JSONDecodeError as exc:
            last = exc
            time.sleep(0.08)
    die("run.json is corrupt after %d reads: %s" % (tries, last))


def atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def tail(path, limit=220):
    return read_text(path).splitlines()[-limit:]


def classify(msg):
    for rx, kind, grp in EVENT_RE:
        m = rx.match(msg)
        if m:
            return kind, (m.group(grp) if grp else "")
    return "note", ""


# ------------------------------------------------------------------- state


def app_name(st, d):
    """Human name for the board header: fan.py --name, else the project dir, else the run id."""
    n = (st.get("name") or "").strip()
    if not n:
        root = (st.get("root") or os.path.dirname(os.path.dirname(os.path.abspath(d))))
        root = root.replace("\\", "/").rstrip("/")
        n = os.path.basename(root) or (st.get("run") or os.path.basename(d))
    return (n[:1].upper() + n[1:])[:40]


def anon(text):
    """`FANOUT_ANON=1` rewrites this user's home out of every path the board prints, so a screenshot
    can be published without leaking a username. Off by default: a local board must show real paths,
    because that is what you click when a worker wrote to the wrong tree."""
    if not os.environ.get("FANOUT_ANON"):
        return text
    for home in {os.path.expanduser("~"), os.path.expanduser("~").replace("/", "\\"),
                 os.path.expanduser("~").replace("\\", "/")}:
        if home and len(home) > 2:
            text = text.replace(home, "~")
    return text


def build(d, run, idle_s=900.0, now=None):
    now = now or dt.datetime.now().timestamp()
    proj = os.path.dirname(os.path.dirname(os.path.abspath(d)))
    st = load_json(os.path.join(d, "run.json"))
    if not st:
        die("run.json missing in " + d + " - rebuild with: fan.py init --root " + os.path.abspath(run))
    events, idx, words = [], {}, {}
    for line in tail(os.path.join(d, "log.jsonl")):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = parse_ts(rec.get("t")) or now
        msg = anon(rec.get("m", ""))
        kind, tid = classify(msg)
        events.append({"t": rec.get("t", ""), "ts": ts, "msg": msg, "type": kind, "task": tid})
        if not tid:
            continue
        k = idx.setdefault(tid, {"created": ts, "sent": None, "active": None,
                                 "closed": None, "last": ts, "lastMsg": msg, "lastType": kind})
        if kind == "task":
            k["created"] = ts
        elif kind == "sent":
            k["sent"] = ts
        elif kind == "done":
            k["closed"] = ts
        elif kind == "mark" and re.search(r"\b(running|attention)\b", msg):
            k["active"] = k["active"] or ts
        k["last"], k["lastMsg"], k["lastType"] = ts, msg, kind

    # agent-fed reports: the board's only window into a sub-session's own words
    reports = 0
    for line in tail(os.path.join(d, REPORTS), 500):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = parse_ts(rec.get("t")) or now
        tid = (rec.get("task") or "").upper()
        kind = rec.get("kind") or "note"
        text = (rec.get("text") or "").strip()
        if not text:
            continue
        reports += 1
        events.append({"t": rec.get("t", ""), "ts": ts, "msg": text, "type": "r-" + kind, "task": tid})
        words[tid] = {"text": text[:280], "kind": kind, "t": rec.get("t", ""), "ts": ts}
    now_ts = events[-1]["ts"] if events else now
    clock = max(now, now_ts)

    # p50 wall time of closed tasks -> the ramp reference. Fallback 600s.
    closed = []
    for t in st["tasks"]:
        k = idx.get(t["id"]) or {}
        a, c = k.get("sent") or k.get("active") or k.get("created"), k.get("closed")
        if c and a and c > a:
            closed.append(c - a)
    p50 = statistics.median(closed) if len(closed) >= 3 else 600.0

    tasks = []
    waves = {}
    for t in st["tasks"]:
        tid = t["id"]
        status = t["status"]
        k = idx.get(tid) or {}
        w = words.get(tid)
        start = k.get("sent") or k.get("active") or k.get("created") or (parse_ts(st.get("created")) or clock)
        owned = t.get("owns") or []
        newest, missing = 0.0, 0
        for rel in owned:
            fp = os.path.join(proj, *(rel.replace("\\", "/").split("/")))
            try:
                newest = max(newest, os.stat(fp).st_mtime)
            except OSError:
                missing += 1
        last_ts = max([k.get("last", start)] + ([w["ts"]] if w else []) + ([newest] if newest else []))
        end = k.get("closed") or clock
        elapsed = max(0.0, end - start) if status in ACTIVE or status in ("done", "partial", "failed") else 0.0
        floor = FLOOR.get(status, 0)
        pct = float(floor)
        flags = []
        if status in ACTIVE:
            pct = floor + (97.0 - floor) * min(1.0, elapsed / p50)
            ho = os.path.join(d, t.get("handoff") or ("handoff/%s.md" % tid))
            if os.path.getsize(ho) if os.path.isfile(ho) else 0:
                if "STATUS" in read_text(ho):
                    pct = max(pct, 88.0)
                    flags.append("handoff_ready")   # shipped, waiting on fan.py done
            if clock - last_ts > idle_s:
                flags.append("stale")
            elif newest and clock - newest < WRITE_LIVE:
                flags.append("writing")
            if status == "attention":
                flags.append("needs_attention")
            if w and w["kind"] in ASKING:
                flags.append("worker_asks")
        closed_at = parse_ts(t.get("verified_at")) or k.get("closed") or 0.0
        if status in ("done", "partial"):
            v_at = parse_ts(t.get("verified_at"))
            for rel in (t.get("owns") or [])[:8]:
                fp = os.path.join(proj, *(rel.replace("\\", "/").split("/")))
                try:
                    if v_at and os.stat(fp).st_mtime > v_at:
                        flags.append("moved_after_close")
                        break
                except OSError:
                    pass
        if status == "partial":
            flags.append("verify_red")
        if status == "failed":
            flags.append("failed")
        if t.get("verify_state") == "drift" or "DRIFT" in (t.get("digest") or ""):
            flags.append("drift")
        pct = round(min(100.0, pct), 1)
        rate = pct / elapsed if elapsed > 3 and pct > 0 else 0.0
        eta = round((100.0 - pct) / rate) if (rate > 0 and pct < 100) else None
        handoff_path = os.path.join(d, t.get("handoff") or ("handoff/%s.md" % tid))
        raw = read_text(handoff_path)
        follow = [ln.strip() for ln in raw.splitlines() if ln.strip().upper().startswith("FOLLOWUP")]
        notes = [ln.strip() for ln in raw.splitlines() if ln.strip().upper().startswith("NOTES")]
        wave = int(t.get("wave", -1))
        lane = waves.setdefault(wave, {"wave": wave, "total": 0, "done": 0, "ids": [], "pct": 0.0})
        lane["total"] += 1
        lane["ids"].append(tid)
        lane["pct"] += pct
        if status in ("done", "partial"):
            lane["done"] += 1
        tasks.append({
            "id": tid, "title": t.get("title") or tid, "kind": t.get("kind", "code"),
            "wave": wave, "status": status, "pct": pct, "flags": flags,
            "elapsed": round(elapsed), "eta": eta, "closedTs": round(closed_at, 1) if closed_at else 0,
            "session": t.get("session") or "", "since": dt.datetime.fromtimestamp(start).strftime(TS_FMT),
            "lastEvent": k.get("lastMsg", ""), "lastEventAge": round(clock - last_ts) if (tid in idx or w) else None,
            "report": (w or {}).get("text", ""), "reportKind": (w or {}).get("kind", ""),
            "reportAge": round(clock - w["ts"]) if w else None,
            "reportLive": status in ACTIVE,
            "writeAge": round(clock - newest) if (newest and status in ACTIVE) else None,
            "ownsOn": len(owned) - missing, "ownsMissing": missing,
            "owns": (t.get("owns") or [])[:6], "ownsCount": len(t.get("owns") or []),
            "deps": t.get("deps") or [], "accept": t.get("accept") or "",
            "verify": t.get("verify_state") or "", "digest": (t.get("digest") or "")[:300],
            "handoffBytes": os.path.getsize(handoff_path) if os.path.isfile(handoff_path) else 0,
            "followups": follow[:4], "notes": notes[:2],
        })
    for lane in waves.values():
        lane["pct"] = round(lane["pct"] / lane["total"], 1) if lane["total"] else 0.0
    wave_list = [waves[x] for x in sorted(waves)]
    unplanned = [x["id"] for x in tasks if x["wave"] < 0]
    aggregate = round(sum(x["pct"] for x in tasks) / len(tasks), 1) if tasks else 0.0
    counts = {}
    for x in tasks:
        counts[x["status"]] = counts.get(x["status"], 0) + 1
    for s in ("ready", "dispatched", "running", "attention", "done", "partial", "blocked", "failed"):
        counts.setdefault(s, 0)
    active = [x for x in tasks if x["status"] in ACTIVE]
    asking = [x["id"] for x in tasks if x["status"] == "attention" or "worker_asks" in x["flags"]]
    open_ids = [x["id"] for x in tasks if x["status"] in UNFINISHED]
    # ETA per active task: its observed rate when one exists, otherwise the same ramp the percent
    # came from. The old form divided by 1e-6 for a task inside its first 3 seconds, so a freshly
    # dispatched wave printed "eta 76444h" - a board number nobody can act on.
    def _eta_secs(x):
        if x["elapsed"] > 3 and x["pct"] > 0:
            return (100.0 - x["pct"]) * x["elapsed"] / x["pct"]
        span = 97.0 - FLOOR.get(x["status"], 0.0)
        return p50 * (100.0 - x["pct"]) / span if span > 0 else 0.0

    remaining = sum(_eta_secs(x) for x in active if x["pct"] > 0)
    fold = os.path.join(d, "FOLD.md")
    fold_info = None
    # One watermark for the whole run: `fan.py fold` rewrites FOLD.md from scratch, so the last fold
    # (file mtime, or its log line when --out sent it elsewhere) supersedes every older close.
    fold_wm = 0.0
    if os.path.isfile(fold):
        stat = os.stat(fold)
        fold_wm = stat.st_mtime
        fold_info = {"bytes": stat.st_size,
                     "mtime": dt.datetime.fromtimestamp(stat.st_mtime).strftime(TS_FMT)}
    fold_wm = max([fold_wm] + [e["ts"] for e in events if e["type"] == "fold"])
    if fold_info:
        fold_info["watermark"] = dt.datetime.fromtimestamp(fold_wm).strftime(TS_FMT)
    return {
        "ok": True,
        "generated": dt.datetime.fromtimestamp(clock).strftime(TS_FMT),
        "serverNow": dt.datetime.now().strftime(TS_FMT),
        "run": {
            "id": st.get("run", run), "name": st.get("name", ""), "kind": st.get("kind", "code"),
            "app": app_name(st, d),
            "root": anon((st.get("root") or "").replace("\\", "/")), "created": st.get("created", ""),
            "maxParallel": st.get("maxParallel", 4), "workspaceId": st.get("workspaceId", ""),
            "globalVerify": st.get("globalVerify", ""), "dir": anon(d.replace("\\", "/")),
        },
        "summary": {
            "total": len(tasks), "aggregate": aggregate, "counts": counts,
            "inflight": len(active), "budget": st.get("maxParallel", 4),
            "waves": len(wave_list), "currentWave": next(
                (x["wave"] for x in wave_list if x["wave"] >= 0 and x["done"] < x["total"]), -1),
            "etaSec": round(remaining) if remaining else None,
            "open": open_ids, "asking": asking, "idleSeconds": idle_s, "p50": round(p50),
            "foldWatermark": round(fold_wm),
            "unplanned": unplanned, "reports": reports,
        },
        "waves": wave_list,
        "tasks": sorted(tasks, key=lambda x: (x["wave"], x["id"])),
        "events": sorted(events, key=lambda e: -e["ts"])[:80],
        "fold": fold_info,
        "moves": next_moves(tasks, active, open_ids, fold_wm),
    }


def next_moves(tasks, active, open_ids, fold_wm=0.0):
    """Derive the exact fan.py / MCP calls the main chat owes next."""
    out = []
    done_ids = {x["id"] for x in tasks if x["status"] in ("done", "partial")}
    for x in tasks:
        if x["status"] == "ready" and all(d in done_ids for d in x["deps"]):
            out.append("fan.py dispatch --task " + x["id"])
    for x in tasks:
        if "handoff_ready" in x["flags"]:
            out.append("fan.py done --task " + x["id"])
        if x["status"] == "attention":
            out.append("read_chat_session(sessionId=%s) -> respond_chat_session_interaction" % (x["session"][:12] or "?"))
        if x["status"] == "failed":
            out.append("fan.py dispatch --task %s --why <reason>" % x["id"])
    for w in sorted({x["wave"] for x in tasks}):
        foldable = [x for x in tasks if x["wave"] == w and x["status"] in ("done", "partial")]
        open_in_w = [x["id"] for x in tasks if x["wave"] == w and x["status"] in UNFINISHED]
        if foldable and not open_in_w:
            newest = max([x.get("closedTs") or 0.0 for x in foldable])
            if newest > fold_wm + 1.0 or (not newest and not fold_wm):
                out.append("fan.py fold --wave %d --done-only" % w)
    if not open_ids and tasks:
        out.append("fan.py archive-args && fan.py doctor")
    for x in active:
        if not x["session"]:
            out.append("fan.py sent --task %s --session <sessionId>" % x["id"])
    ids = [x["session"] for x in active if x["session"]]
    if ids:
        out.append("wait_chat_sessions(ids=%s, timeoutMs=0)" % ",".join(i[:8] for i in ids[:8]))
    return out[:8]


# ------------------------------------------------------------------- process mgmt


def probe(port, timeout=0.4):
    if not port:
        return False
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=timeout) as r:
            return r.read(16).decode("utf-8", "replace").strip() == "ok"
    except Exception:
        return False


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        try:
            r = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid), "/NH"],
                               capture_output=True, text=True)
            return str(pid) in (r.stdout or "")
        except OSError:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def print_launch(url, d):
    print("  open  paste into node_repl (Qoder in-app browser, never an external one):")
    print("        var { createBrowserAgent } = await import('@qoder-space/in-app-browser');")
    print("        var tab = await (await (await createBrowserAgent()).browsers.get('in-app')).tabs.new();")
    print("        await tab.goto('%s');" % url)
    print("        nodeRepl.write(await tab.automation.waitFor(['AGGREGATE PROGRESS'], 12000));")
    clash = [f for f in ("dashboard.html", "dashboard.py", "watch.py") if os.path.isfile(os.path.join(d, f))]
    if clash:
        print("  NOTE  hand-rolled board in the run dir (%s) - superseded by this one; stop "
              "regenerating it and let the operator delete it." % ", ".join(clash))


def cmd_up(root, run, d, port, idle):
    cur = load_json(os.path.join(d, PIDFILE)) or {}
    if probe(cur.get("port")):
        print("MONITOR ALREADY UP  %s  pid=%s" % (cur.get("url"), cur.get("pid")))
        print_launch(cur.get("url"), d)
        return 0
    port = port or free_port()
    log = open(os.path.join(d, LOGFILE), "ab", buffering=0)
    argv = [sys.executable, "-I", os.path.abspath(__file__), "serve",
            "--root", root, "--run", run, "--port", str(port), "--idle", str(idle)]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL, cwd=root, **kw)
    for _i in range(60):
        rec = load_json(os.path.join(d, PIDFILE)) or {}
        if probe(rec.get("port")):
            url = rec.get("url")
            print("MONITOR UP  %s  pid=%s  run=%s" % (url, rec.get("pid"), run))
            print("  api   %sapi/state" % url)
            print("  log   %s" % os.path.join(d, LOGFILE).replace("\\", "/"))
            print_launch(url, d)
            return 0
        time.sleep(0.25)
    die("monitor did not answer /healthz within 15s - see %s" % os.path.join(d, LOGFILE).replace("\\", "/"))


def cmd_down(d):
    cur = load_json(os.path.join(d, PIDFILE)) or {}
    pid, port = cur.get("pid"), cur.get("port")
    if not pid and not probe(port):
        print("MONITOR DOWN  (no pidfile)")
        return 0
    if pid_alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, text=True)
        else:
            os.kill(int(pid), 15)
    for _i in range(20):
        if not probe(port, 0.3):
            break
        time.sleep(0.2)
    try:
        os.remove(os.path.join(d, PIDFILE))
    except OSError:
        pass
    print("MONITOR DOWN  pid=%s port=%s  still_serving=%s" % (pid, port, probe(port, 0.3)))
    return 0


def cmd_url(d):
    cur = load_json(os.path.join(d, PIDFILE)) or {}
    if probe(cur.get("port")):
        print(cur.get("url") or "http://127.0.0.1:%d/" % cur["port"])
        return 0
    print("DOWN  pidfile=%s port=%s" % (bool(cur), cur.get("port")))
    return 1


def cmd_emit(d, st, a):
    ids = {t["id"] for t in (st or {}).get("tasks", [])}
    tid = (a.task or "").upper().strip()
    if tid and ids and tid not in ids:
        die("unknown task %s - this run has %s" % (tid, ",".join(sorted(ids))))
    if a.kind not in KINDS:
        die("bad --kind %s; use one of %s" % (a.kind, ",".join(KINDS)))
    rec = {"t": now_str(), "kind": a.kind, "text": a.text.strip()}
    if tid:
        rec["task"] = tid
    with open(os.path.join(d, REPORTS), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("EMITTED  %s -> %s  %d chars" % (rec["kind"], tid or "run", len(rec["text"])))
    return 0


# ------------------------------------------------------------------- text mode


def bar(pct, width=14):
    filled = int(round(pct / 100.0 * width))
    return "#" * filled + "." * (width - filled)


def hhmmss(sec):
    if sec is None:
        return "-"
    sec = int(sec)
    return ("%dh%02dm" % (sec // 3600, (sec % 3600) // 60)) if sec >= 3600 else ("%dm%02ds" % (sec // 60, sec % 60))


def render_text(state):
    s, r = state["summary"], state["run"]
    lines = []
    lines.append("FANOUT %s  run=%s  kind=%s  root=%s" % (r["app"], r["id"], r["kind"], r["root"]))
    lines.append("WAVE %d/%d   aggregate %5.1f%% [%s]   inflight %d/%d   eta %s   p50 %ds   reports %d"
                 % (max(s["currentWave"], 0) + 1, s["waves"], s["aggregate"],
                    bar(s["aggregate"]), s["inflight"], s["budget"],
                    hhmmss(s["etaSec"]), s["p50"], s["reports"]))
    lines.append("STATE " + "  ".join("%s=%d" % (k, v) for k, v in sorted(s["counts"].items()) if v))
    if s["asking"]:
        lines.append("ASKING " + ", ".join(s["asking"]))
    lines.append("")
    for x in state["tasks"]:
        mark = {"done": "+", "partial": "~", "failed": "!", "attention": "?",
                "running": ">", "dispatched": "-", "ready": " ", "blocked": "x"}.get(x["status"], " ")
        extra = hhmmss(x["eta"]) if x["eta"] else (x["verify"] or "")
        if x["flags"]:
            extra += ("  " if extra else "") + ",".join(x["flags"])
        lines.append(" %s %-9s %5.1f%% [%s] %-24s %s" % (
            mark, x["id"], x["pct"], bar(x["pct"]), hhmmss(x["elapsed"]), x["title"][:34]))
        if extra:
            lines.append("           -> " + extra)
        if x.get("report"):
            lines.append("           %s: %s" % ("said" if x.get("reportLive") else "note", x["report"][:110]))
    lines.append("")
    lines.append("OPEN  " + (", ".join(s["open"]) or "none"))
    lines.append("FOLD  " + (("%d B  %s" % (state["fold"]["bytes"], state["fold"]["mtime"])) if state["fold"] else "not written"))
    lines.append("")
    lines.append("EVENTS")
    for ev in state["events"][:12]:
        lines.append("  %s  %-11s %s" % (ev["t"], ev["type"], ev["msg"][:80]))
    lines.append("")
    lines.append("NEXT")
    for m in state["moves"]:
        lines.append("  $ " + m)
    if not state["moves"]:
        lines.append("  (nothing owed)")
    return "\n".join(lines)


# ------------------------------------------------------------------- http mode


class Handler(BaseHTTPRequestHandler):
    root = "."
    run = "latest"
    idle = 900.0

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path in ("/api/state", "/api/state.json"):
                d, run = run_dir(self.root, self.run)
                self._send(200, json.dumps(build(d, run, self.idle), ensure_ascii=False), "application/json")
            elif path in ("/", "/index.html", "/monitor.html"):
                html = read_text(WEB)
                if not html:
                    self._send(404, "missing monitor.html", "text/plain")
                    return
                # First paint carries the state. A page that only fills in on the 1.5 s poll shows
                # an empty skeleton to anything that screenshots it, and reads as dead on a slow
                # feed; inlining `build()` makes the served document the board, not its shell.
                try:
                    d, run = run_dir(self.root, self.run)
                    boot = json.dumps(build(d, run, self.idle), ensure_ascii=False)
                    boot = boot.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
                    html = html.replace(BOOT_SLOT, "<script>window.__BOOT__=%s;</script>" % boot, 1)
                except (SystemExit, OSError, ValueError):
                    html = html.replace(BOOT_SLOT, "", 1)   # poll-only fallback still renders
                self._send(200, html, "text/html; charset=utf-8")
            elif path == "/healthz":
                self._send(200, "ok", "text/plain")
            else:
                self._send(404, "not found", "text/plain")
        except SystemExit as exc:  # die() inside build
            self._send(500, json.dumps({"ok": False, "error": str(exc)}), "application/json")


def serve(d, run, root, port, idle):
    srv = None
    for candidate in [port] + ([port + i for i in range(1, 12)] if port else []):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if srv is None:
        die("no free port from %d" % port)
    Handler.root, Handler.run, Handler.idle = root, run, idle
    url = "http://127.0.0.1:%d/" % port
    atomic(os.path.join(d, PIDFILE), json.dumps(
        {"pid": os.getpid(), "port": port, "url": url, "root": root.replace("\\", "/"),
         "run": run, "idle": idle, "started": now_str()}, indent=2))
    print("FANOUT MONITOR  run=%s  %s  pid=%d" % (run, url, os.getpid()), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            os.remove(os.path.join(d, PIDFILE))
        except OSError:
            pass


BASE = os.path.dirname(HERE)
OPS_DOC_ALIAS = {"status": "state"}


def cmd_check():
    """Gate the docs against the code: ops, kinds, percents, defaults, routes and the DOM hooks the
    snippets name have to match what this file and monitor.html actually do. Exists because SKILL.md
    shipped an ops list two entries short of the parser and nothing noticed. No run, no server."""

    def rd(*parts):
        try:
            with open(os.path.join(BASE, *parts), "r", encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""

    code = rd("scripts", "watch.py")
    skill = rd("SKILL.md")
    mon = rd("references", "monitor.md")
    web = rd("scripts", "monitor.html")
    got = []
    bad = []

    def ok(cond, label):
        (got if cond else bad).append(label)

    ok(bool(code and skill and mon and web), "code+docs readable")
    m = re.search(r"choices=\[([^\]]+)\]", code)
    ops = re.findall(r'"(\w+)"', m.group(1)) if m else []
    ok(len(ops) >= 5, "parser ops: %s" % ",".join(ops))
    sec = skill.split("## Monitor board")[1].split("\n## ")[0] if "## Monitor board" in skill else ""
    paren = re.findall(r"\(`([a-z]+(?: [a-z]+)+)`\)", sec)
    doc_ops = set(paren[0].split()) if paren else set()
    ok(doc_ops == set(ops), "SKILL.md ops list == parser ops (undocumented: %s)"
       % (",".join(sorted(set(ops) - doc_ops)) or "none"))
    for op in ops:
        name = OPS_DOC_ALIAS.get(op, op)
        ok(re.search(r"\b%s\b" % name, mon) is not None, "monitor.md documents %s" % op)
    ok("Never build your own board." in skill, "SKILL.md bans a hand-rolled board")
    ok("`file://`" in skill and "Chrome" in skill, "SKILL.md bans file:// + external browser")
    ok("WRITE_LIVE" in mon and "on disk" in mon, "monitor.md documents owned-file liveness")
    w0 = [{"id": "T01", "wave": 0, "status": "done", "deps": [], "flags": [],
           "session": "s1", "closedTs": 1000.0}]
    fl = "fan.py fold --wave 0 --done-only"
    ok(fl in next_moves(w0, [], []), "fold owed when the wave was never folded")
    ok(fl not in next_moves(w0, [], [], 2000.0), "fold cleared once the wave is folded")
    ok(fl in next_moves([dict(w0[0], closedTs=3000.0)], [], [], 2000.0),
       "fold owed again when a close postdates the fold")
    ok("watermark" in mon, "monitor.md documents the fold watermark")
    ok('"app": app_name(st, d)' in code, "state payload carries the app name")
    ok("def app_name(st, d):" in code, "app_name precedence helper exists")
    for hook in ('class="tube"', 'class="cap"', 'class="face"', 'class="water"', 'class="wv"'):
        ok(hook in web, "board renders %s" % hook)
    ok("tabIndex = 0" in web, "cards are keyboard-reachable for the slosh")
    ok(all(x in web for x in ("inkFor", "hueOf", "faceFor", "AC2")),
       "board JS has the hue/ink/face/accent generators")
    ok("@property --fl" in web and "var(--fl,0)" in web, "tube level is a registered property")
    ok("prefers-reduced-motion" in web, "board respects prefers-reduced-motion")
    seg = web[web.find(".pill{"):web.find("--- feed")] if ".pill{" in web else ""
    ok(seg and "color:var(--dim" not in seg, "no card text painted with a mid-grey token")
    ok("constant luminance" in mon and "inkFor" in mon, "monitor.md documents the ink model")
    snap = rd("scripts", "snap.py")
    ok(bool(snap) and "--virtual-time-budget" in snap and "--screenshot" in snap,
       "scripts/snap.py ships the headless capture")
    mot = rd("scripts", "motion.js")
    ok(bool(mot) and "entrance animation replayed" in mot and "Page.captureScreenshot" in mot,
       "scripts/motion.js asserts hover/slosh on rendered pixels")
    ok("snap.py" in mon and "motion.js" in mon, "monitor.md documents both capture tools")
    jar = rd("scripts", "jar.py")
    ok(bool(jar) and "360" in jar, "scripts/jar.py ships the ink sweep")
    ok("jar.py" in mon, "monitor.md points at the jar audit")
    names = re.findall(r"@keyframes (\w[\w-]*)", web)
    dupe = sorted({n for n in names if names.count(n) > 1})
    ok(len(names) == len(set(names)), "every @keyframes name is unique%s"
       % ("" if not dupe else ": " + ",".join(dupe)))
    ok("eyblink" in web and "animation:eyblink" in web, "faces blink on their own keyframe")
    ok('.card[data-pop]:not(.slosh){animation:none}' in web,
       "a finished slosh cannot replay the entrance animation")
    ok('d.dataset.pop = "1"' in web, "cards mark their entrance as done")
    ok("--face:" in web and "flex:0 0 var(--face)" in web and "width:var(--face)" in web,
       "the avatar size has one knob and the face box follows it")
    ok('viewBox="2 2 28 28"' in web, "faces fill their box instead of padding to 32")
    ok("transform-box:fill-box" in web and "transform-origin:center" in web,
       "the blink pivot is the eyes group, not a viewBox coordinate")
    kl = re.search(r"## Report kinds\n\n`([^`]+)`", mon)
    ok(list(KINDS) == (kl.group(1).split() if kl else []), "KINDS == monitor.md report kinds")
    rows = {}
    for line in mon.split("\n"):
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0].startswith("`"):
            num = re.match(r"(\d+)", cells[1])
            if num:
                for st_name in re.findall(r"`(\w+)`", cells[0]):
                    rows[st_name] = int(num.group(1))
    off = ["%s doc=%s code=%s" % (k, rows.get(k), FLOOR[k]) for k in FLOOR if rows.get(k) != FLOOR[k]]
    ok(not off, "FLOOR == monitor.md progress table%s" % ("" if not off else ": " + "; ".join(off)))
    idle = re.search(r'"--idle", type=float, default=([\d.]+)', code)
    ok(bool(idle) and ("default %d" % int(float(idle.group(1)))) in mon, "idle default quoted in docs")
    for name in (PIDFILE, REPORTS, LOGFILE):
        ok(name in mon, "monitor.md names %s" % name)
    get = code.split("def do_GET")[1].split("def serve")[0] if "def do_GET" in code else ""
    served = set(re.findall(r'"(/[A-Za-z0-9._/-]*)"', get))
    ok({"/healthz", "/api/state"} <= served, "routes served: %s" % ",".join(sorted(served)))
    ok("/healthz" in mon and "/api/state" in mon, "monitor.md quotes the real routes")
    ok(("FANOUT_ANON" in code) == ("FANOUT_ANON" in mon),
       "FANOUT_ANON is in watch.py and monitor.md together (it is what keeps a published shot clean)")
    claimed = set(re.findall(r"`(/[a-z][A-Za-z0-9._/-]*)`", mon + sec))
    fake = sorted(x for x in claimed if x not in served)
    ok(not fake, "no doc-invented HTTP route: %s" % (",".join(fake) or "none"))
    # The board's own script must parse. One nested double quote inside a JS string literal
    # ("… python -I "$SKILL_DIR/…" …") killed the whole <script> at parse time: the chrome rendered,
    # every card stayed empty, and no text-level check noticed. `node --check` when node exists,
    # an odd-bare-quote line scan when it does not.
    js_blocks = re.findall(r"<script>(.*?)</script>", web, re.S)
    ok(len(js_blocks) >= 1, "monitor.html has a <script> block to syntax-check")
    node = None
    for cand in ("node", "node.exe"):
        r = subprocess.run([cand, "--version"], capture_output=True, text=True)
        if r.returncode == 0:
            node = cand
            break
    jsbad = []
    import tempfile
    for i, body in enumerate(js_blocks):
        if not node:
            for ln, line in enumerate(body.splitlines(), 1):
                q = line.count('"') - 2 * line.count('\\"')
                if q % 2 and "`" not in line and "'" not in line:
                    jsbad.append("block %d line %d: unbalanced \" in %s" % (i, ln, line.strip()[:60]))
            continue
        fd, tmp = tempfile.mkstemp(suffix=".js")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        r = subprocess.run([node, "--check", tmp], capture_output=True, text=True)
        os.unlink(tmp)
        if r.returncode:
            jsbad.append("block %d: %s" % (i, (r.stderr or "").strip().splitlines()[-1:][0][:120]))
    ok(not jsbad, "monitor.html script parses (%s)" % ("node --check" if node else "quote scan"))

    for tok in re.findall(r"waitFor\(\[\s*'([^']+)'", mon):
        ok(tok in web, "waitFor token '%s' is in monitor.html" % tok)
    for sel in re.findall(r"querySelector(?:All)?\('#([\w-]+)", mon):
        ok('id="%s"' % sel in web, "#%s exists in monitor.html" % sel)
    for phrase in ("MONITOR ALREADY UP", "still_serving", "DETACHED_PROCESS"):
        ok(phrase in code, "lifecycle string %s in code" % phrase)
    print("CHECK pass=%d fail=%d" % (len(got), len(bad)))
    for line in bad:
        print("  FAIL " + line)
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description="fan-out run monitor")
    ap.add_argument("cmd", nargs="?", default="up",
                    choices=["up", "down", "url", "state", "status", "emit", "serve", "check"])
    ap.add_argument("--root", default="", help="project dir containing .fanout")
    ap.add_argument("--run", default="latest", help="run id, or 'latest'")
    ap.add_argument("--port", type=int, default=0, help="0 = pick a free port (serve defaults to 8787)")
    ap.add_argument("--idle", type=float, default=900.0,
                    help="seconds without an event before a worker is called stale")
    ap.add_argument("--task", default="", help="emit: task id")
    ap.add_argument("--kind", default="note", help="emit: " + ",".join(KINDS))
    ap.add_argument("--text", default="", help="emit: the line the board shows")
    ap.add_argument("--json", action="store_true", help="state: dump the JSON payload")
    a = ap.parse_args()
    if a.cmd == "check":
        sys.exit(cmd_check())
    root = resolve_root(a.root)
    d, run = run_dir(root, a.run)
    st = load_json(os.path.join(d, "run.json"))

    if a.cmd in ("state", "status"):
        print(json.dumps(build(d, run, a.idle), ensure_ascii=False, indent=2) if a.json
              else render_text(build(d, run, a.idle)))
        return
    if a.cmd == "emit":
        if not a.text.strip():
            die("emit needs --text")
        sys.exit(cmd_emit(d, st, a))
    if a.cmd == "up":
        sys.exit(cmd_up(root, run, d, a.port, a.idle))
    if a.cmd == "url":
        sys.exit(cmd_url(d))
    if a.cmd == "down":
        sys.exit(cmd_down(d))
    # serve
    port = a.port or DEF_PORT
    print("FANOUT MONITOR  run=%s  dir=%s  port=%d" % (run, d.replace("\\", "/"), port))
    serve(d, run, root, port, a.idle)


if __name__ == "__main__":
    main()
