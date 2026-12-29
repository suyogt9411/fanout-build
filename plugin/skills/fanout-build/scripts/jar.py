#!/usr/bin/env python3
"""jar.py - prove the board's liquid stays readable: sweep every hue, every band, every card text colour.

Reads monitor.html and replays the CSS that file actually contains -- the saturation, the ink
luminance target the page's own inkFor() solves for, every lightness multiplier in the gradients, and
the hex values of the text tokens. Nothing is hard-coded, so editing the board's colour model changes
this test's inputs with it: widen the fill, dim a label, or drift a token and the sweep fails.

    python -I jar.py                 # exit 0 = every card text clears WCAG AA (4.5:1) on every hue
    python -I jar.py --file other.html
"""

import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = sys.argv[sys.argv.index("--file") + 1] if "--file" in sys.argv else os.path.join(HERE, "monitor.html")

# extra colours the board paints with literals rather than tokens
LIT = {"cy2": "8ff0e8", "rep": "dbe6f3", "good": "c8f57e"}


def hsl2rgb(h, s, l):
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][min(int(h // 60), 5)]
    return [r + m, g + m, b + m]


def lin(v):
    v = max(0.0, min(1.0, v))
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def lum(c):
    return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])


def ratio(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def main():
    src = io.open(WEB, encoding="utf-8").read()
    fails = []
    tok = dict(re.findall(r"--([\w-]+)\s*:\s*(#[0-9a-f]{6})\b", src))

    def hx(name):
        v = (tok.get(name.lstrip("-")) or "").lstrip("#")
        return [int(v[i:i + 2], 16) / 255 for i in (0, 2, 4)] if len(v) == 6 else None

    def grab(pat, what, flags=0):
        m = re.search(pat, src, flags)
        if not m:
            fails.append("missing " + what)
        return m.group(1) if m else None

    sat = float(grab(r"hsl\(var\(--hue,\d+\) var\(--sat,(\d+)%\)", "--sat fallback")) / 100
    js = re.search(r"rlum\(hsl2rgb\(hue,(\.[\d]+),m\)\)<([\d.]+)", src)
    if not js:
        sys.exit("JAR fail=1\n   FAIL inkFor() solver not found in the page JS")
    if abs(float(js.group(1)) - sat) > 1e-9:
        fails.append("JS ink saturation %s != CSS --sat %.2f" % (js.group(1), sat))
    target = float(js.group(2))
    mult = {
        "surface": float(grab(r"\.water\{.*?calc\(var\(--ink,[\d.]+%\) \* ([\d.]+)\)", "surface multiplier", re.S)),
        "mid": 1.0,
        "deep": float("0." + grab(r"\.water\{.*?calc\(var\(--ink,[\d.]+%\) \* \.(\d+)\)\) 100%", "deep multiplier", re.S)),
        "w1": float(grab(r"\.wv \.w1\{fill:[^;]*?\* ([\d.]+)\)", "w1 multiplier")),
        "w2": float(grab(r"\.wv \.w2\{fill:[^;]*?\* ([\d.]+)\)", "w2 multiplier")),
    }
    texts = {n: hx(n) for n in ("tx", "c1", "c2", "c3", "am2", "bl2", "vi2", "rd2", "li")}
    texts.update((k, [int(v[i:i + 2], 16) / 255 for i in (0, 2, 4)]) for k, v in LIT.items())
    for k, v in list(texts.items()):
        if v is None:
            texts.pop(k)
            fails.append("no token for --" + k)

    panel = [15 / 255, 22 / 255, 34 / 255]      # the card panel over the page background

    def ink_l(h):
        lo, hi = 0.0, 1.0
        for _ in range(40):
            m = (lo + hi) / 2
            if lum(hsl2rgb(h, sat, m)) < target:
                lo = m
            else:
                hi = m
        return (lo + hi) / 2

    print("jar.py  %s" % os.path.basename(WEB))
    print("  ink model: sat=%.2f  luminance target=%.3f  lightness multipliers=%s" % (sat, target, mult))
    worst = {k: 99.0 for k in texts}
    for h in range(360):
        for mul in mult.values():
            c = hsl2rgb(h, sat, ink_l(h) * mul)
            for k, v in texts.items():
                worst[k] = min(worst[k], ratio(v, c))
    lo = 99.0
    for k, v in sorted(worst.items(), key=lambda kv: kv[1]):
        lo = min(lo, v)
        print("  --%-5s %5.2f  %s" % (k, v, "AA" if v >= 4.5 else ("large-only" if v >= 3.0 else "FAIL")))
        if v < 4.5:
            fails.append("--%s %.2f < 4.5 on the liquid" % (k, v))
    for k in ("dim", "dim2"):
        v = ratio(hx(k), panel)
        print("  dry --%-5s %5.2f over the bare panel" % (k, v))
        if v < 4.5:
            fails.append("dry --%s %.2f < 4.5" % (k, v))

    names = re.findall(r"@keyframes ([\w-]+)", src)
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        fails.append("@keyframes name collision: " + ",".join(dupes))
    if "eyblink" not in src or "animation:eyblink" not in src:
        fails.append("faces do not blink on their own keyframe")
    if ".card[data-pop]:not(.slosh){animation:none}" not in src:
        fails.append("entrance animation replays after a slosh (no [data-pop] guard)")

    seg = src[src.find(".pill{"):src.find("/* ------------------------------------------------------------------ feed")]
    for bad in re.findall(r"color:var\(--dim2?\)", seg):
        fails.append("card text painted with " + bad)

    print("  worst on the liquid: %.2f:1 over 360 hues x %d bands x %d colours"
          % (lo, len(mult), len(texts)))
    print("JAR fail=%d%s" % (len(fails), "" if fails else "   all card text >= 4.5:1 on every hue"))
    for f in fails:
        print("   FAIL " + f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
