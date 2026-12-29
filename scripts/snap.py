#!/usr/bin/env python3
"""snap.py - photograph the live fanout board without the in-app Browser panel.

The chat's built-in Browser refuses screenshots while its surface is hidden
(NATIVE_BROWSER_VIEWPORT_UNAVAILABLE, visible=false, viewport=0x0), which is most of the time in a
background orchestrator turn. A headless Chrome/Edge on the same box renders the same URL with the
same CSS engine and writes a PNG, so the visual proof never depends on the panel being open.

    python -I snap.py --port 63161                      # -> fanout-board.png (2x, 1440x1180)
    python -I snap.py --url http://127.0.0.1:63161/ --out board.png --scale 2 --budget 12000

Exit 0 only if a PNG of at least --min bytes appeared, so an empty or unstyled frame fails the run
instead of quietly producing a black square. No network beyond localhost; nothing is uploaded.
"""

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]


def browser():
    for c in CANDIDATES:
        if os.path.exists(c):
            return c
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        p = subprocess.run(["which", name], capture_output=True, text=True).stdout.strip() if os.name != "nt" else ""
        if p:
            return p
    sys.exit("SNAP fail=1\n   no Chrome/Edge binary found; pass --bin")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, help="monitor port from watch.py up")
    ap.add_argument("--url", help="full board URL (default http://127.0.0.1:<port>/)")
    ap.add_argument("--out", default="fanout-board.png")
    ap.add_argument("--window", default="1440,1180")
    ap.add_argument("--scale", type=float, default=2.0)
    ap.add_argument("--budget", type=int, default=12000, help="virtual-time ms so the 1.5s poll lands")
    ap.add_argument("--min", type=int, default=20000, help="reject a PNG smaller than this")
    ap.add_argument("--bin", dest="bin", help="explicit chrome/edge path")
    ap.add_argument("--keep-profile", action="store_true",
                    help="leave the throwaway Chrome profile dir on disk (for debugging a render)")
    a = ap.parse_args()

    url = a.url or ("http://127.0.0.1:%d/" % a.port if a.port else None)
    if not url:
        sys.exit("SNAP fail=1\n   pass --port or --url")
    exe = a.bin or browser()
    out = os.path.abspath(a.out)
    profile = tempfile.mkdtemp(prefix="fanout-snap-")
    cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--hide-scrollbars", "--user-data-dir=" + profile, "--window-size=" + a.window,
           "--force-device-scale-factor=%g" % a.scale, "--virtual-time-budget=%d" % a.budget,
           "--screenshot=" + out, url]
    env = dict(os.environ, NO_PROXY="*", no_proxy="*")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=180)
    finally:
        # A headless Chrome profile is 4-6 MB and nobody reads it twice; without this a run that
        # takes a dozen board frames leaves a dozen directories behind in TEMP.
        if not a.keep_profile:
            shutil.rmtree(profile, ignore_errors=True)
    for _ in range(20):
        if os.path.exists(out) and os.path.getsize(out) > 0:
            break
        time.sleep(0.25)
    if not os.path.exists(out):
        sys.exit("SNAP fail=1\n   no PNG written\n   %s" % (r.stderr or r.stdout)[-400:])
    b = open(out, "rb").read()
    w, h = struct.unpack(">II", b[16:24])
    n = len(b)
    print("snap.py  %s" % os.path.basename(exe))
    print("  %s  %dx%d  %.0f KB  <- %s" % (out, w, h, n / 1024.0, url))
    if n < a.min:
        sys.exit("SNAP fail=1\n   %d B < --min %d: the page rendered empty or unstyled" % (n, a.min))
    print("SNAP fail=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
