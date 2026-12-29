#!/usr/bin/env python3
"""sync_plugin.py — mirror the root skill into plugin/skills/fanout-build/.

    python tools/sync_plugin.py           # write the copy
    python tools/sync_plugin.py --check   # exit 1 on any drift (CI gate)
"""
import argparse
import filecmp
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARTS = ["SKILL.md", "references", "scripts"]
DEST = os.path.join("plugin", "skills", "fanout-build")


def pairs():
    for part in PARTS:
        s = os.path.join(ROOT, part)
        if os.path.isfile(s):
            yield s, os.path.join(ROOT, DEST, part)
        else:
            for dirpath, dirnames, filenames in os.walk(s):
                dirnames[:] = [d for d in dirnames if d != "__pycache__"]
                for f in sorted(filenames):
                    a = os.path.join(dirpath, f)
                    yield a, os.path.join(ROOT, DEST, os.path.relpath(a, ROOT))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="report drift, change nothing")
    a = ap.parse_args()
    drift, missing, count = [], [], 0
    for src, dst in pairs():
        count += 1
        rel = os.path.relpath(dst, ROOT)
        if not os.path.isfile(dst):
            missing.append(rel)
        elif not filecmp.cmp(src, dst, shallow=False):
            drift.append(rel)
    extra = []
    droot = os.path.join(ROOT, DEST)
    if os.path.isdir(droot):
        for dirpath, dirnames, filenames in os.walk(droot):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for f in filenames:
                inside = os.path.relpath(os.path.join(dirpath, f), droot)
                if not os.path.isfile(os.path.join(ROOT, inside)):
                    extra.append(os.path.join(DEST, inside).replace("\\", "/"))
    if a.check:
        print("SYNC files=%d drift=%d missing=%d extra=%d" % (count, len(drift), len(missing),
                                                              len(extra)))
        for group, label in ((drift, "drift"), (missing, "missing"), (extra, "extra")):
            for x in group:
                print("  %s: %s" % (label, x))
        return 1 if (drift or missing or extra) else 0
    for src, dst in pairs():
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    print("SYNC wrote %d files -> %s" % (count, DEST))
    return 0


if __name__ == "__main__":
    sys.exit(main())
