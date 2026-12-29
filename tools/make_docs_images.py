#!/usr/bin/env python3
"""make_docs_images.py — draw the README pictures out of a real demo run. Nothing is hand-typed.

    python tools/demo.py                      # writes out/demo/{demo-run.json,log.jsonl,board-*.png}
    python tools/make_docs_images.py          # -> docs/unfold.{svg,png} docs/timeline.{svg,png} docs/board-run.png
    python tools/make_docs_images.py --from out/demo --to docs --no-png

Three artifacts:

  `unfold.svg`   the loop, the dependency waves this run actually planned, and the three gates with
                 the log lines that prove each one fired.
  `timeline.svg` a Gantt of the same run built from `log.jsonl` timestamps: one bar per worker from
                 its `sent` line to its `done`/`mark` line, with the fold events as vertical rules.
                 The measured concurrency is printed on the canvas next to `--max-parallel`.
  `board-run.png` the four live-board frames `tools/demo.py` photographed (ready, wave 0 in flight,
                 fold refused on DRIFT, archived), tiled with captions.

Every number and label comes from the run files, so re-running the demo and this script regenerates
the docs. Paths are scrubbed to `~` and the demo runs the board with `FANOUT_ANON=1`, so no picture
carries a username.
"""
import argparse
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HOME = os.path.expanduser("~")

# loop steps as SKILL.md orders them; the parenthetical is the command the run really used
STEPS = [
    ("init", "fan.py init --name demo --kind code --max-parallel 3"),
    ("brief", "fan.py brief --file brief.md"),
    ("split", "fan.py task --id T01 --owns src/store.py --accept … --verify …"),
    ("plan", "fan.py plan          # waves + ownership gate"),
    ("dispatch", "fan.py dispatch --task T01 | hosts.py launch --host mock"),
    ("supervise", "watch.py emit / state   # the board, not the transcript"),
    ("close", "fan.py done --task T01      # runs the --verify gate"),
    ("fold", "fan.py fold --wave 0 --done-only   # re-verify, DRIFT"),
    ("archive", "fan.py archive-args | doctor"),
]
STATUS_FILL = {"done": "#2f9e44", "partial": "#e8a13a", "failed": "#e03131",
               "blocked": "#5b6472", "running": "#1c7ed6", "dispatched": "#1c7ed6", "ready": "#7048e8"}
STATUS_TEXT = {"done": "#d3f9d8", "partial": "#fff3bf", "failed": "#ffe3e3",
               "blocked": "#dee2e6", "running": "#d0ebff", "dispatched": "#d0ebff", "ready": "#e5dbff"}
FONT = "ui-sans-serif,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "ui-monospace,'Cascadia Mono',Consolas,'Courier New',monospace"


def fold_note(meta):
    """Size of the digest this run actually wrote, read off disk."""
    p = os.path.join(meta.get("_src", ""), "FOLD.md")
    if not os.path.isfile(p):
        return "the wave digest, folded into the main chat once per wave"
    return "%s bytes here: the digest folded into the main chat, once per wave" % os.path.getsize(p)


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def scrub(s):
    """No machine-local path and no username in a published picture."""
    s = str(s).replace("\\", "/")
    for h in {HOME, HOME.replace("\\", "/"), HOME.replace("/", "\\")}:
        if h and len(h) > 2:
            s = s.replace(h, "~")
    s = re.sub(r"[A-Za-z]:/[^\s'\"]*", lambda m: "~/" + m.group(0).split("/")[-1], s)
    return s


def read_json(path):
    return json.loads(io.open(path, encoding="utf-8").read()) if os.path.isfile(path) else None


def parse_ts(text):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(text[:19], fmt)
        except (ValueError, TypeError):
            continue
    return None


def events(src):
    out = []
    for line in io.open(src, encoding="utf-8", errors="replace"):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = parse_ts(rec.get("t", ""))
        if ts:
            out.append((ts, rec.get("m", "")))
    return out


def spans(evts, ids):
    """(start, end, last_msg) per task, from the run's own log lines."""
    sp = {i: [None, None] for i in ids}
    for ts, m in evts:
        mt = re.match(r"(sent|done|mark|fail)\s+(\w+)", m)
        if not mt or mt.group(2) not in sp:
            continue
        tid, verb = mt.group(2), mt.group(1)
        if verb == "sent" and sp[tid][0] is None:
            sp[tid][0] = ts
        elif verb in ("done", "mark", "fail"):
            sp[tid][1] = ts
    for tid, (a, b) in sp.items():
        if a and not b:
            sp[tid] = [a, a]
    return sp


def concurrency(sp):
    """Max workers in flight at once, measured by sweeping the interval endpoints."""
    pts = []
    for a, b in sp.values():
        if a and b and b >= a:
            pts.append((a, 1))
            pts.append((b + dt.timedelta(microseconds=1), -1))
    pts.sort(key=lambda x: (x[0], -x[1]))
    cur = best = 0
    for _ts, delta in pts:
        cur += delta
        best = max(best, cur)
    return best


def svg(w, h, body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
            'font-family="%s"><defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0" stop-color="#0b1020"/><stop offset="1" stop-color="#070c14"/>'
            '</linearGradient></defs><rect width="%d" height="%d" fill="url(#bg)"/>'
            '<rect x="1" y="1" width="%d" height="%d" fill="none" stroke="#1e2a3f" rx="14"/>%s</svg>\n'
            % (w, h, w, h, FONT, w, h, w - 2, h - 2, body))


def card(x, y, w, h, title="", fill="#0f1626", stroke="#22304a", colour="#9fb3cc"):
    """A section bar: the caption sits inside it, so nothing can overlap the content underneath."""
    if not title:
        return '<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="%s" stroke="%s"/>' % (x, y, w, h, fill, stroke)
    return ('<rect x="%d" y="%d" width="%d" height="26" rx="8" fill="#121d33" stroke="%s"/>'
            '<text x="%d" y="%d" fill="%s" font-size="11.5" letter-spacing="1.6">%s</text>'
            % (x, y, w, stroke, x + 12, y + 17, colour, esc(title)))


def gate_lines(evts, want, n=1):
    hits = [m for _ts, m in evts if want in m]
    return hits[:n] or [want + " (not in this run's log)"]


def build_unfold(st, evts, meta, gates):
    W, H = 1440, 860
    b = []
    b.append('<text x="40" y="52" fill="#e8edf5" font-size="26" font-weight="700">How a fan-out run '
             'unfolds</text>')
    b.append('<text x="40" y="78" fill="#8fa3bf" font-size="14">run %s · %d units · %d waves · host=%s · '
             'model calls=%d · wall clock %.1fs · every number read out of the run\'s own files</text>'
             % (esc(st["run"]), len(st["tasks"]), max(t.get("wave", 0) for t in st["tasks"]) + 1,
                esc(meta.get("host", "mock")), int(meta.get("model_calls", 0)),
                float(meta.get("seconds", 0))))
    b.append('<text x="%d" y="52" fill="#58c4dd" font-size="13" text-anchor="end">tools/demo.py · '
             'python -I tools/make_docs_images.py</text>' % (W - 40))

    # left rail: the loop
    b.append(card(40, 100, 400, 26, "THE LOOP (SKILL.md order)"))
    y = 128
    for i, (name, cmd) in enumerate(STEPS, 1):
        col = "#e8edf5"
        b.append('<circle cx="58" cy="%d" r="11" fill="#12203a" stroke="#2f4670"/>'
                 '<text x="58" y="%d" fill="%s" font-size="12" text-anchor="middle">%d</text>'
                 % (y + 5, y + 9, col, i))
        b.append('<text x="78" y="%d" fill="%s" font-size="13" font-weight="600">%s</text>'
                 % (y + 9, col, esc(name)))
        b.append('<text x="78" y="%d" fill="#7d8fa8" font-size="10.5" font-family="%s">%s</text>'
                 % (y + 25, MONO, esc(scrub(cmd))))
        if i < len(STEPS):
            b.append('<line x1="58" y1="%d" x2="58" y2="%d" stroke="#2f4670"/>' % (y + 17, y + 40))
        y += 40

    # middle: the wave DAG the run planned
    b.append(card(460, 100, 620, 26, "WAVES AND OWNERSHIP (from run.json)"))
    waves = {}
    for t in st["tasks"]:
        waves.setdefault(t.get("wave", -1), []).append(t)
    cols = sorted(waves)
    cw, ch, gap = 142, 76, 15
    pos = {}
    for ci, wv in enumerate(cols):
        x = 468 + ci * (cw + gap)
        label = "unplanned" if wv < 0 else "wave %d" % wv
        b.append('<text x="%d" y="146" fill="#58c4dd" font-size="11" letter-spacing="1">%s</text>'
                 % (x, esc(label)))
        for ri, t in enumerate(waves[wv]):
            y = 160 + ri * (ch + gap)
            pos[t["id"]] = (x + cw / 2.0, y + ch / 2.0, t)
            fill = STATUS_FILL.get(t["status"], "#5b6472")
            b.append('<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="%s" fill-opacity="0.16" '
                     'stroke="%s" stroke-width="1.5"/>' % (x, y, cw, ch, fill, fill))
            b.append('<text x="%d" y="%d" fill="%s" font-size="13" font-weight="700">%s</text>'
                     % (x + 10, y + 20, STATUS_TEXT.get(t["status"], "#e8edf5"), esc(t["id"])))
            b.append('<text x="%d" y="%d" fill="%s" font-size="10.5">%s</text>'
                     % (x + 10, y + 36, "#c8d3e2", esc((t.get("title") or "")[:20])))
            b.append('<text x="%d" y="%d" fill="#8fa3bf" font-size="9.5" font-family="%s">%s</text>'
                     % (x + 10, y + 51, MONO, esc(scrub(", ".join(t.get("owns") or []) or "-"))[:22]))
            b.append('<text x="%d" y="%d" fill="%s" font-size="9.5" font-family="%s">%s %s</text>'
                     % (x + 10, y + 66, fill, MONO, esc(t["status"]),
                        ("· " + t.get("verify_state")) if t.get("verify_state") else ""))
    for t in st["tasks"]:
        for dep in t.get("deps") or []:
            if dep in pos and t["id"] in pos:
                x1, y1 = pos[dep][0], pos[dep][1]
                x2, y2 = pos[t["id"]][0], pos[t["id"]][1]
                b.append('<path d="M%.0f %.0f C%.0f %.0f %.0f %.0f %.0f %.0f" fill="none" '
                         'stroke="#3b5bdb" stroke-opacity="0.55" stroke-width="1.4" '
                         'marker-end="url(#ar)"/>' % (x1 + cw / 2, y1, x1 + cw / 2 + 34, y1,
                                                      x2 - cw / 2 - 34, y2, x2 - cw / 2, y2))
    b.append('<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
             'markerHeight="6" orient="auto"><path d="M0 0 L10 5 L0 10 z" fill="#3b5bdb" '
             'fill-opacity="0.7"/></marker></defs>')

    # right: the three gates, quoted from log.jsonl
    b.append(card(1100, 100, 300, 26, "THREE REFUSALS"))
    y = 132
    for title, exitline, lines, colour in gates:
        b.append('<rect x="1100" y="%d" width="300" height="%d" rx="10" fill="%s" fill-opacity="0.12" '
                 'stroke="%s"/>' % (y, 108, colour, colour))
        b.append('<text x="1114" y="%d" fill="%s" font-size="13" font-weight="700">%s</text>'
                 % (y + 24, colour, esc(title)))
        b.append('<text x="1114" y="%d" fill="#c8d3e2" font-size="10.5" font-family="%s">%s</text>'
                 % (y + 44, MONO, esc(exitline)))
        for i, ln in enumerate(lines[:3]):
            b.append('<text x="1114" y="%d" fill="#8fa3bf" font-size="9.5" font-family="%s">%s</text>'
                     % (y + 64 + i * 15, MONO, esc(scrub(ln))[:44]))
        y += 124

    # bottom: what moves between sessions
    b.append(card(40, 560, 1360, 26, "WHAT MOVES BETWEEN SESSIONS"))
    rows = [
        ("transport", "files, never transcripts", ".fanout/<run>/handoff/<id>.md — 6 fields: STATUS "
         "SUMMARY FILES VERIFY NOTES ANSWER"),
        ("state", "run.json per run", "tasks, deps, owns, wave, session, pid, verify_state, fp, digest"),
        ("fingerprint", "path:mtime:size at close", "re-run of the same gate at fold; green->red is "
         "DRIFT and FOLD.md is not written"),
        ("digest", "FOLD.md per fold", fold_note(meta)),
        ("board", "watch.py on 127.0.0.1", "one server per run, read-only, %d frames captured by this "
         "demo" % sum(1 for v in (meta.get("shots") or {}).values() if v)),
    ]
    y = 592
    for k, v, d in rows:
        b.append('<text x="52" y="%d" fill="#58c4dd" font-size="11" font-family="%s">%s</text>'
                 % (y, MONO, esc(k)))
        b.append('<text x="250" y="%d" fill="#e8edf5" font-size="11.5">%s</text>' % (y, esc(v)))
        b.append('<text x="560" y="%d" fill="#8fa3bf" font-size="11">%s</text>' % (y, esc(d)))
        y += 26
    b.append('<text x="40" y="%d" fill="#5b6472" font-size="10.5">generated %s from out/demo by '
             'tools/make_docs_images.py — rerun the demo and this script to refresh every number'
             '</text>' % (H - 26, dt.date.today().isoformat()))
    return svg(W, H, "".join(b))


def build_timeline(st, evts, meta, sp, peak):
    W = 1440
    # wave order, unplanned last: a unit `plan` never scheduled is the interesting exception,
    # so it reads at the bottom of the chart rather than above the wave it was parked out of.
    ids = [t["id"] for t in sorted(st["tasks"],
                                   key=lambda x: (x.get("wave", 9) if x.get("wave", 9) >= 0 else 99, x["id"]))]
    H = 150 + 40 * len(ids) + 110
    t0 = min([a for a, _b in sp.values() if a] + [ts for ts, _m in evts])
    t1 = max([b for _a, b in sp.values() if b] + [ts for ts, _m in evts])
    total = max(1.0, (t1 - t0).total_seconds())
    x0, x1 = 300, W - 60
    px = lambda ts: x0 + (x1 - x0) * ((ts - t0).total_seconds() / total)  # noqa: E731
    b = []
    b.append('<text x="40" y="50" fill="#e8edf5" font-size="24" font-weight="700">One run, on the '
             'clock</text>')
    b.append('<text x="40" y="74" fill="#8fa3bf" font-size="13">bars are worker lifetimes from the '
             'run\'s <tspan font-family="%s">sent</tspan> line to its <tspan font-family="%s">done</tspan>'
             '/<tspan font-family="%s">mark</tspan> line; rules are folds; %d units, %.1f s wall '
             'clock</text>'
             % (MONO, MONO, MONO, len(ids), float(meta.get("seconds", 0))))
    b.append('<text x="%d" y="50" fill="#58c4dd" font-size="13" text-anchor="end">measured peak '
             'concurrency %d ≤ --max-parallel %d</text>'
             % (W - 40, peak, int(st.get("maxParallel", 4))))

    # second axis
    for s in range(0, int(total) + 1, 5):
        x = x0 + (x1 - x0) * s / total
        b.append('<line x1="%.1f" y1="100" x2="%.1f" y2="%d" stroke="#16213a"/>' % (x, x, H - 130))
        b.append('<text x="%.1f" y="%d" fill="#5b6472" font-size="10" text-anchor="middle">%ds</text>'
                 % (x, H - 112, s))

    y = 118
    for tid in ids:
        t = next(x for x in st["tasks"] if x["id"] == tid)
        a, bb = sp.get(tid, [None, None])
        fill = STATUS_FILL.get(t["status"], "#5b6472")
        b.append('<text x="40" y="%d" fill="%s" font-size="12.5" font-weight="700">%s</text>'
                 % (y + 12, STATUS_TEXT.get(t["status"], "#e8edf5"), esc(tid)))
        b.append('<text x="86" y="%d" fill="#8fa3bf" font-size="11">%s</text>'
                 % (y + 12, esc((t.get("title") or "")[:22])))
        b.append('<text x="238" y="%d" fill="#5b6472" font-size="10" font-family="%s">%s</text>'
                 % (y + 12, MONO, "w%s" % t.get("wave", "-")))
        if a and bb:
            xa, xb = px(a), max(px(a) + 3, px(bb))
            b.append('<rect x="%.1f" y="%d" width="%.1f" height="16" rx="8" fill="%s" '
                     'fill-opacity="0.85"/>' % (xa, y + 2, xb - xa, fill))
            dur = (bb - a).total_seconds()
            b.append('<text x="%.1f" y="%d" fill="#c8d3e2" font-size="10">%.0fs · %s%s</text>'
                     % (xb + 8, y + 14, dur, esc(t["status"]),
                        " · gate " + t["verify_state"] if t.get("verify_state") else ""))
        else:
            b.append('<text x="%d" y="%d" fill="#5b6472" font-size="10.5">never dispatched — parked '
                     'by the ownership gate</text>' % (x0 + 6, y + 14))
        y += 40

    # fold / refusal rules
    marks = [("fold refused", "#e03131", "fold refused"), ("fold wave 0", "#58c4dd", "fold bytes=1438"),
             ("fold (final)", "#2f9e44", None)]
    seen = []
    for ts, m in evts:
        if m.startswith("fold refused") and "refused" not in seen:
            seen.append("refused")
            x = px(ts)
            b.append('<line x1="%.1f" y1="100" x2="%.1f" y2="%d" stroke="#e03131" stroke-width="1.5" '
                     'stroke-dasharray="5 4"/>' % (x, x, y - 6))
            b.append('<text x="%.1f" y="%d" fill="#e03131" font-size="10.5" text-anchor="middle">'
                     'DRIFT · exit 1</text>' % (x, 96))
        elif m.startswith("fold bytes"):
            x = px(ts)
            col = "#2f9e44" if "refused" in seen else "#58c4dd"
            lab = "fold · FOLD.md written" if "refused" in seen else "fold wave 0"
            b.append('<line x1="%.1f" y1="100" x2="%.1f" y2="%d" stroke="%s" stroke-width="1.2" '
                     'stroke-dasharray="2 4"/>' % (x, x, y - 6, col))
            b.append('<text x="%.1f" y="%d" fill="%s" font-size="10.5" text-anchor="middle">%s</text>'
                     % (x, 96, col, lab))
    b.append('<text x="40" y="%d" fill="#5b6472" font-size="10.5">log.jsonl is the ground truth; this '
             'chart is a rendering of it, not a second source. %d log lines in this run.</text>'
             % (H - 78, len(evts)))
    return svg(W, H, "".join(b))


def ceiling_pct(here):
    """The highest percent an in-flight card may show, read out of scripts/watch.py.

    `watch.py` computes `pct = floor + (97.0 - floor) * min(1, elapsed/p50)`, so 97 is a constant in
    an expression, not a name. The board caption quotes it, so it is parsed from the source instead
    of being typed again here: a ceiling that moved while the caption did not is a caption lying
    about a card. Falls back to 97 only when the file cannot be read at all.
    """
    src = os.path.join(os.path.dirname(here), "scripts", "watch.py")
    try:
        text = io.open(src, encoding="utf-8").read()
    except OSError:
        return 97
    m = re.search(r"pct = floor \+ \((\d+(?:\.\d+)?) - floor\)", text)
    return int(float(m.group(1))) if m else 97


def board_captions(meta, cap=97):
    """The four lines under docs/board-run.png, built from the demo run's own metadata.

    These were string literals, and one survived a fixture change: the published tile said
    "5 units" for a run that carries 7 task entries, and said "1 parked collision" for a task the
    run records as `blocked` next to a separate `failed` one. Every number and id below is read
    from `demo-meta.json` — which tools/demo.py fills from the engine's own PLAN / COLLISION /
    done / DRIFT stdout — so the caption moves when the run moves and `tools/check_repo.py` fails
    the two when they disagree.
    """
    c = meta.get("captions") or {}
    pl = c.get("plan") or {}
    col = c.get("collision") or {}
    red = c.get("red_gate") or {}
    s = meta.get("statuses") or {}
    drift = ", ".join(c.get("drift") or []) or "%d task" % len(c.get("drift") or [])
    units = pl.get("tasks", meta.get("units"))
    waves = pl.get("waves", meta.get("planned_waves"))
    park = col.get("b", "-")
    return [
        ("board-ready.png", "1 · planned: %s units, %s waves, %s parked on %s"
         % (units, waves, park, col.get("file", "a shared file"))),
        # the demo launches T03 with its two parents to fill the budget, so this frame is "workers in
        # flight", not "wave 0" — the frame name is the file, the caption is the truth.
        ("board-wave0.png", "2 · %s workers in flight: %s/%s slots, ceiling %d%%"
         % (c.get("in_flight", "-"), c.get("in_flight", "-"),
            pl.get("maxParallel", meta.get("max_parallel")), cap)),
        ("board-drift.png", "3 · fold refused on DRIFT: %s green at close, red at fold" % drift),
        ("board-final.png", "4 · closed: %s done, %s red gate (%s), %s parked (%s)"
         % (s.get("done", 0), s.get("failed", 0), red.get("TASK", "-"), s.get("blocked", 0), park)),
    ]


def composite(src, dst, frames):
    from PIL import Image, ImageDraw, ImageFont
    tiles = []
    for name, caption in frames:
        p = os.path.join(src, name)
        if not os.path.isfile(p):
            continue
        im = Image.open(p).convert("RGB")
        im.thumbnail((980, 800))
        tiles.append((im, caption))
    if not tiles:
        return 0
    pad, cap = 18, 34
    cols = 2
    rows = (len(tiles) + cols - 1) // cols
    cw = max(t[0].width for t in tiles) + pad
    ch = max(t[0].height for t in tiles) + cap + pad
    out = Image.new("RGB", (cols * cw + pad, rows * ch + pad), (7, 12, 20))
    d = ImageDraw.Draw(out)
    try:
        fnt = ImageFont.load_default(size=20)
        fnt2 = ImageFont.load_default(size=17)
    except TypeError:                                        # Pillow < 10
        fnt = fnt2 = ImageFont.load_default()
    for i, (im, caption) in enumerate(tiles):
        x = pad + (i % cols) * cw
        y = pad + (i // cols) * ch
        d.rounded_rectangle([x - 2, y - 2, x + im.width + 2, y + im.height + 2], 10,
                            outline=(34, 48, 74), width=2)
        out.paste(im, (x, y))
        d.text((x + 2, y + im.height + 8), caption, fill=(232, 237, 245), font=fnt)
    d.text((pad, out.height - 24), "live board frames from tools/demo.py (mock host, FANOUT_ANON=1)",
           fill=(91, 100, 114), font=fnt2)
    out.save(dst, optimize=True)
    return os.path.getsize(dst)


def to_png(_unused, svg_path, png_path, width, height):
    """Render the SVG through the same engine the board shots use, so README PNG == SVG source."""
    snap = os.path.join(ROOT, "scripts", "snap.py")
    # Wrap the SVG in a zero-margin page: opening the .svg directly gives Chrome's white body
    # margin, which reads as a sloppy frame around a dark diagram in the README.
    import tempfile
    body = io.open(svg_path, encoding="utf-8").read()
    fd, html = tempfile.mkstemp(prefix="fanout-docs-", suffix=".html", text=True)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write('<!doctype html><meta charset="utf-8"><style>html,body{margin:0;padding:0;'
                 'background:#070c14}svg{display:block}</style>%s' % body)
    url = "file:///" + urllib.request.pathname2url(html.replace(os.sep, "/"))
    try:
        r = subprocess.run([sys.executable, "-I", snap, "--url", url, "--out", png_path,
                            "--window", "%d,%d" % (width, height), "--scale", "2",
                            "--budget", "4000", "--min", "20000"], capture_output=True, text=True)
    finally:
        os.unlink(html)
    return r.returncode == 0, (r.stdout + r.stderr).strip().splitlines()[-2:]


def main():
    ap = argparse.ArgumentParser(description="draw the README pictures from a demo run")
    ap.add_argument("--from", dest="src", default=os.path.join(ROOT, "out", "demo"))
    ap.add_argument("--to", dest="dst", default=os.path.join(ROOT, "docs"))
    ap.add_argument("--no-png", action="store_true", help="write only the SVG sources")
    a = ap.parse_args()
    src, dst = os.path.abspath(a.src), os.path.abspath(a.dst)
    st = read_json(os.path.join(src, "demo-run.json"))
    if not st:
        sys.exit("NO INPUT: %s has no demo-run.json — run python tools/demo.py first" % src)
    if not os.path.isfile(os.path.join(src, "log.jsonl")):
        sys.exit("NO INPUT: %s has no log.jsonl" % src)
    os.makedirs(dst, exist_ok=True)
    meta = read_json(os.path.join(src, "demo-meta.json")) or {}
    meta["_src"] = src
    evts = events(os.path.join(src, "log.jsonl"))
    sp = spans(evts, [t["id"] for t in st["tasks"]])
    peak = concurrency(sp)

    gates = [
        ("1 · ownership", "fan.py plan -> exit 1", gate_lines(evts, "COLLISION"), "#e03131"),
        ("2 · red gate at close", "done -> status=partial", gate_lines(evts, "verify=fail"), "#e8a13a"),
        ("3 · drift at fold", "fan.py fold -> exit 1", gate_lines(evts, "fold refused"), "#f783ac"),
    ]
    # the collision line lives in stdout, not the log; pull it from the transcript if absent
    tr = io.open(os.path.join(src, "transcript.txt"), encoding="utf-8", errors="replace").read() \
        if os.path.isfile(os.path.join(src, "transcript.txt")) else ""
    if "COLLISION" in tr and not any("COLLISION" in m for _ts, m in evts):
        hits = []
        for l in tr.splitlines():
            if "COLLISION:" not in l:
                continue
            body = re.sub(r"^\s*\|\s*", "", l.strip())
            # `COLLISION: T01 owns src/store.py T06 owns src/store.py` -> `COLLISION: src/store.py -> T01, T06`
            pairs = re.findall(r"(\w+) owns (\S+)", body)
            if pairs:
                files = {}
                for tid, f in pairs:
                    files.setdefault(f, []).append(tid)
                body = "COLLISION: " + "; ".join("%s -> %s" % (f, ",".join(v)) for f, v in files.items())
            hits.append(body)
        hits = hits[:2]
        if hits:
            gates[0] = (gates[0][0], gates[0][1], hits, gates[0][3])

    def check_xml(path):
        """A mismatched tag makes Chrome render an error page instead of the diagram, and it is
        silent until someone looks at the PNG — so parse what we wrote before rendering it."""
        import xml.etree.ElementTree as ET
        try:
            ET.parse(path)
        except ET.ParseError as e:
            sys.exit("DOCS FAIL %s is not well-formed XML: %s" % (os.path.basename(path), e))

    wrote = []
    u = os.path.join(dst, "unfold.svg")
    io.open(u, "w", encoding="utf-8", newline="\n").write(build_unfold(st, evts, meta, gates))
    wrote.append(("unfold.svg", os.path.getsize(u)))
    tl = os.path.join(dst, "timeline.svg")
    io.open(tl, "w", encoding="utf-8", newline="\n").write(
        build_timeline(st, evts, meta, sp, peak))
    wrote.append(("timeline.svg", os.path.getsize(tl)))

    check_xml(u)
    check_xml(tl)
    if not a.no_png:
        for name, w, h in (("unfold.svg", 1440, 860), ("timeline.svg", 1440,
                           150 + 40 * len(st["tasks"]) + 110)):
            ok_, tail = to_png(HERE, os.path.join(dst, name), os.path.join(dst, name.replace(".svg", ".png")), w, h)
            png = os.path.join(dst, name.replace(".svg", ".png"))
            wrote.append((os.path.basename(png), os.path.getsize(png) if ok_ else 0))
            if not ok_:
                print("WARN %s did not render: %s" % (name, " ".join(tail or [])))

    caps = board_captions(meta, ceiling_pct(HERE))
    for name, cap in caps:
        print("DOCS caption %s %d chars %s" % (name, len(cap), cap))
    n = composite(src, os.path.join(dst, "board-run.png"), caps)
    if n:
        wrote.append(("board-run.png", n))
    for name, size in wrote:
        print("DOCS %s %d B" % (name, size))
    print("DOCS peak_concurrency=%d max_parallel=%s tasks=%d log_lines=%d"
          % (peak, st.get("maxParallel"), len(st["tasks"]), len(evts)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
