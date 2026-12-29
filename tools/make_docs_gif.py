#!/usr/bin/env python3
"""make_docs_gif.py — turn one live board card into docs/fanout.gif.

    python tools/make_docs_gif.py                  # -> docs/fanout.gif (+ out/gif/ frames)
    python tools/make_docs_gif.py --keep           # leave the frames and the run dir for inspection
    python tools/make_docs_gif.py --width 640      # narrower loop, fewer bytes
    python tools/make_docs_gif.py --stitch-only --width 640  # re-cut kept frames, no browser needed

What it does, in order: builds a throwaway run whose unit is a real `unittest` gate, starts the
board, starts a throwaway headless Chrome, lets `scripts/gif.js` photograph one card through six
phases (blink · ramp · ship · fill · hover · slosh), then stitches those PNGs into the loop with Pillow.

The fills are not drawn here. `gif.js` calls `hosts.py launch`, then `fan.py mark --status running`,
then `fan.py done` — so the card travels ready 0% -> running 35% -> shipped 88% -> done 100% through
the same state file a real wave writes, and each step plays out on the jar's own CSS transition. The
mock double normally ships within a second, which would skip the running state entirely, so the run
sets `FANOUT_MOCK_DELAY`: the generated worker sleeps that long before writing its handoff.
`FANOUT_ANON=1` keeps the author's home out of the published frames, the same line `tools/demo.py`
sets for the stills.

Needs a real Chrome/Edge and `node` (both are why this is not in CI, exactly like snap.py and
motion.js). Exit 0 only if every phase produced frames, the loop is a sane size, and the last frame
is a green card.
"""
import argparse
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
S = os.path.join(ROOT, "scripts")
PY = sys.executable
TEST_SRC = 'import unittest\n\n\nclass Store(unittest.TestCase):\n    def test_round_trip(self):\n' \
           '        self.assertEqual(sorted([3, 1, 2]), [1, 2, 3])\n'
# how long the double holds its handoff back, so the board has a running card to film. 12 s is what
# the shipped loop was filmed with: it leaves ~4 s of real time after the ramp phase for the card to
# sit at 35% with the wave moving, which is the beat the README's "climbs to 35 when a child is
# launched" line points at. Shorter and the double ships before the camera is aimed at the ship leg.
DELAY = "12"
# per-frame hold in ms: the lid stays shut for a beat, each fill reads as motion, the loop ends still
HOLD = {"blink": 260, "ramp": 150, "ship": 170, "fill": 150, "hover": 190, "slosh": 130}
LAST = 1500


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sh(argv, cwd=None, env=None, timeout=None):
    if not timeout:
        return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    try:
        return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", "timed out after %ds" % timeout)


def stitch(frames_dir, a):
    """Frames -> docs/fanout.gif, then the gates on the loop itself.

    Split out so `--stitch-only` can re-cut the palette or the width from kept frames in a second,
    without a browser, a board or another three-minute film.
    """
    rc = 1
    from PIL import Image
    meta = json.loads(io.open(os.path.join(frames_dir, "meta.json"), encoding="utf-8").read())
    names = [f["file"] for f in meta["frames"]]
    imgs = [Image.open(os.path.join(frames_dir, n)).convert("RGB") for n in names]
    if not imgs:
        raise SystemExit("GIF fail=1\n   no frames came back from gif.js")
    w = a.width
    h = round(imgs[0].height * (w / float(imgs[0].width)))
    imgs = [im.resize((w, h), Image.LANCZOS) for im in imgs]
    k = max(i for i, f in enumerate(meta["frames"]) if f["phase"] == "fill")
    base = imgs[k].quantize(colors=a.colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    # Error diffusion is what makes a GIF of a UI heavy: it turns every flat fill into per-frame noise,
    # so consecutive frames stop matching and the diff optimiser has nothing to reuse. At 256 colours the
    # board's own gradients survive quantising untouched, so the default is no dither and 3x fewer bytes.
    dither = Image.Dither.FLOYDSTEINBERG if a.dither else Image.Dither.NONE
    loop = [im.quantize(palette=base, dither=dither) for im in imgs]
    durs = [HOLD.get(f["phase"], 120) for f in meta["frames"]]
    durs[-1] = LAST
    out = os.path.abspath(a.out)
    loop[0].save(out, save_all=True, append_images=loop[1:], duration=durs, loop=0,
                 optimize=True, disposal=1)
    size = os.path.getsize(out)
    kb = size / 1024.0
    fails = []
    if kb < a.min_kb:
        fails.append("%.0f KB < --min-kb %d: not a picture" % (kb, a.min_kb))
    if kb > a.max_kb:
        fails.append("%.0f KB > --max-kb %d: too heavy for a README" % (kb, a.max_kb))
    fills = [f for f in meta["frames"] if f["phase"] == "fill"]
    if not fills or float(fills[-1]["pct"]) < 100:
        fails.append("the last fill frame is not a green card (%s)"
                     % (fills[-1]["pct"] if fills else "no fill frames"))
    # the loop has to travel: a card filmed only at 100% is a still image with extra steps
    seen = [f for f in meta["frames"] if f.get("pct") is not None]
    low = min(float(f["pct"]) for f in seen) if seen else 0
    if len(set(round(float(f["pct"])) for f in seen)) < 4:
        fails.append("the card only ever shows %s percent states"
                     % len(set(round(float(f["pct"])) for f in seen)))
    if not low < 40:
        fails.append("no frame is below 40%% (lowest %d): the loop never shows a job starting" % low)
    if len(set(durs[:-1])) < 3:
        fails.append("every frame holds the same time - the loop has no rhythm")
    # gif.js already fails the run on a clipped card, so this only prints the margin it landed with
    card = meta.get("card", {})
    print("GIF frames=%d %dx%d %.0f KB loop=infinite -> %s" % (len(loop), w, h, kb,
          os.path.relpath(out, ROOT).replace("\\", "/")))
    print("  travel %d%% -> %d%% -> %d%% -> 100%%  palette from fill frame %d" % (
        low, max((float(f["pct"]) for f in meta["frames"] if f["phase"] == "ramp"), default=0),
        max((float(f["pct"]) for f in meta["frames"] if f["phase"] == "ship"), default=0), k))
    clip_h = (card.get("clip") or {}).get("height") or 0
    print("  crop   ready=%spx tallest=%spx clip=%dpx margin=%d  palette=%d colours dither=%s" % (
        card.get("ready_height"), card.get("max_height"), clip_h,
        clip_h - (card.get("max_height") or 0), a.colors, "fs" if a.dither else "none"))
    for ph in ("blink", "ramp", "ship", "fill", "hover", "slosh"):
        print("  %-6s n=%d hold=%dms" % (ph, sum(1 for f in meta["frames"] if f["phase"] == ph), HOLD[ph]))
    if fails:
        for f in fails:
            print("  FAIL " + f)
        rc = 1
    else:
        print("DOCSGIF fail=0")
        rc = 0
    return rc


def main():
    ap = argparse.ArgumentParser(description="capture the board card loop -> docs/fanout.gif")
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "fanout.gif"))
    ap.add_argument("--frames", default=os.path.join(ROOT, "out", "gif"), help="where the PNG frames go")
    ap.add_argument("--width", type=int, default=720, help="loop width in px (height follows)")
    ap.add_argument("--colors", type=int, default=256,
                    help="global palette size: the board is flat colour, so 256 costs nothing and needs no dither")
    ap.add_argument("--dither", action="store_true",
                    help="Floyd-Steinberg error diffusion: smoother gradients, ~3x the bytes (1466 KB vs 504 KB)")
    ap.add_argument("--max-kb", type=int, default=1900, help="reject a loop bigger than this (GitHub cap)")
    ap.add_argument("--min-kb", type=int, default=60, help="reject a loop this small: it is not a picture")
    ap.add_argument("--keep", action="store_true", help="keep frames, run dir and Chrome profile")
    ap.add_argument("--delay", default=DELAY, help="seconds the mock double holds its handoff back")
    ap.add_argument("--stitch-only", action="store_true",
                    help="skip the browser: re-cut the loop from the frames already in --frames")
    ap.add_argument("--pad", default="40",
                    help="px added to the ready-state crop so the card never outgrows the frame (gif.js checks it)")
    a = ap.parse_args()
    # dont_write_bytecode for the `import snap` below and PYTHONDONTWRITEBYTECODE for every child, so
    # filming the loop cannot leave a scripts/__pycache__ in a tree that tools/check_repo.py publishes.
    sys.dont_write_bytecode = True
    env = dict(os.environ, NO_PROXY="*", no_proxy="*", FANOUT_ANON="1",
               FANOUT_MOCK_DELAY=str(a.delay), PYTHONDONTWRITEBYTECODE="1")
    frames_dir = os.path.abspath(a.frames)
    if a.stitch_only:
        return stitch(frames_dir, a)
    shutil.rmtree(frames_dir, ignore_errors=True)
    os.makedirs(frames_dir, exist_ok=True)

    # ---- 1. a run whose gate is a real test run, so the green card means something ------------
    proj = tempfile.mkdtemp(prefix="fanout-gif-")
    os.makedirs(os.path.join(proj, "tests"), exist_ok=True)
    io.open(os.path.join(proj, "tests", "test_store.py"), "w", encoding="utf-8", newline="\n").write(TEST_SRC)
    io.open(os.path.join(proj, "brief.md"), "w", encoding="utf-8", newline="\n").write(
        "# brief\n\nOne unit: make the store's test pass. The card in docs/fanout.gif is this task.\n")
    fan = [PY, "-I", os.path.join(S, "fan.py")]
    for leg in (["init", "--name", "gif", "--kind", "code", "--max-parallel", "2"],
                ["brief", "--file", "brief.md", "--root", proj],
                ["task", "--id", "T01", "--title", "unit tests for the store", "--kind", "code",
                 "--owns", "tests/test_store.py", "--accept", "the store test passes",
                 "--verify", "python -m unittest discover -s tests -q"],
                ["plan", "--root", proj]):
        r = sh(fan + leg, cwd=proj, env=env)
        if r.returncode:
            sys.exit("GIF fail=1\n   %s -> %s" % (leg[0], (r.stdout + r.stderr).strip()[-300:]))
    sh(fan + ["dispatch", "--task", "T01", "--root", proj], cwd=proj, env=env)
    # No launch here: gif.js launches the double itself, so the card is filmed travelling out of the
    # ready state instead of arriving already shipped. That is what FANOUT_MOCK_DELAY is for.

    # ---- 2. the board, then a throwaway Chrome on its own debug port -------------------------
    up = sh([PY, "-I", os.path.join(S, "watch.py"), "up", "--root", proj], cwd=proj, env=env)
    port = next((int(x) for x in (up.stdout or "").replace("/", " ").replace(":", " ").split()
                 if x.isdigit() and len(x) >= 4), 0)
    if not port:
        sys.exit("GIF fail=1\n   watch.py up printed no port\n   " + (up.stdout + up.stderr)[-300:])
    sys.path.insert(0, S)
    import snap                                                       # reuse the browser finder
    try:
        exe = snap.browser()
    except SystemExit:
        sys.exit("GIF fail=1\n   no Chrome/Edge on this box; docs/fanout.gif ships as captured")
    cdp = free_port()
    profile = tempfile.mkdtemp(prefix="fanout-gif-chrome-")
    chrome = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run",
                               "--no-default-browser-check", "--hide-scrollbars",
                               "--user-data-dir=" + profile, "--remote-debugging-port=%d" % cdp,
                               "--window-size=1440,1180", "--force-device-scale-factor=2", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    rc = 1
    try:
        for _ in range(60):
            if sh(["node", "-e", "fetch('http://127.0.0.1:%d/json/list').then(r=>r.json())" % cdp],
                  env=env).returncode == 0:
                break
            time.sleep(0.4)
        g = sh(["node", os.path.join(S, "gif.js"), "--port", str(port), "--cdp", str(cdp),
                "--out", frames_dir, "--root", proj, "--task", "T01", "--py", PY,
                "--fan", os.path.join(S, "fan.py"), "--hosts", os.path.join(S, "hosts.py"),
                "--delay", str(a.delay), "--pad", str(a.pad)], cwd=ROOT, env=env, timeout=420)
        print(g.stdout.strip())
        if g.stderr.strip():
            print((g.stderr or "").strip()[-400:])
        if g.returncode:
            raise SystemExit("GIF fail=1\n   gif.js exited %d" % g.returncode)

        # ---- 3. stitch: one palette for the whole loop, so colours cannot flicker --------------
        rc = stitch(frames_dir, a)
    finally:
        chrome.kill()
        chrome.wait(timeout=30)
        # a headless profile is 4-6 MB and nobody reads it twice (the same leak snap.py had)
        if not a.keep:
            shutil.rmtree(profile, ignore_errors=True)
            shutil.rmtree(proj, ignore_errors=True)
        else:
            print("KEPT    frames=%s profile=%s run=%s" % (frames_dir, profile, proj))
        sh([PY, "-I", os.path.join(S, "watch.py"), "down", "--root", proj], cwd=proj, env=env)
    return rc


if __name__ == "__main__":
    sys.exit(main())
