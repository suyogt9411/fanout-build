#!/usr/bin/env python3
"""prior_art_matrix.py — grep-count the load-bearing concepts across docs, offline.

    python tools/prior_art_matrix.py                       # this repo only
    python tools/prior_art_matrix.py --doc label=path.md   # repeatable; add a competitor doc
    python tools/prior_art_matrix.py --selftest            # proves the counters, writes nothing

A "difference" claim is only worth what its measurement is worth, so this is the measurement that
backs the matrix in `references/prior-art.md`: one regex per concept, counted over the primary doc
of each project (its `SKILL.md` or `README.md`) against this repo's full doc+script set. Counts are
**mentions**, not a source audit of the other project — a competitor can implement an idea under
different vocabulary and this scan will not see it. The tool prints that caveat itself.
"""
import argparse
import io
import os
import re
import sys

# (label, pattern) — patterns are matched case-insensitively over raw text
CONCEPTS = [
    ("brief",       r"brief"),
    ("owns",        r"ownership|\bowns\b|disjoint|worktree"),
    ("waves",       r"\bwave\b|dependenc|topolog"),
    ("handoff",     r"handoff|hand-off"),
    ("fingerprint", r"mtime|fingerprint|st_mtime|checksum"),
    ("re-verify",   r"re-?verif|drift|staleness"),
    ("fold",        r"\bfold\b|digest"),
    ("board",       r"\bboard\b|monitor|dashboard|kanban"),
    ("hosts",       r"claude|cursor|codex|grok|opencode|gemini|qoder"),
    ("exit-codes",  r"exit code|exit status|\bexit [0-9]"),
    ("installer",   r"install\.(sh|ps1)|skills/|\.claude/skills|\.cursor/skills"),
    ("packaging",   r"plugin\.json|marketplace|plugin install"),
    ("gates",       r"selftest|check_repo|\bCI\b|test suite"),
    ("lifecycle",   r"archive|restore|rename|stop\b"),
]
OWN = ["SKILL.md", "README.md", "AGENTS.md", "references/hosts.md", "references/host-facts.md",
       "references/api.md", "references/monitor.md", "scripts/fan.py", "scripts/hosts.py",
       "scripts/watch.py", "tools/check_repo.py", "tools/install.sh"]
ZERO_COLS = ("fingerprint", "re-verify", "fold", "board", "exit-codes", "packaging")


def read(path):
    with io.open(path, encoding="utf-8", errors="replace") as f:
        return f.read().lower()


def counts(text):
    return {label: len(re.findall(pat, text)) for label, pat in CONCEPTS}


def main():
    ap = argparse.ArgumentParser(description="count fan-out concepts across docs")
    ap.add_argument("--doc", action="append", default=[],
                    help="label=path of a competitor doc (repeatable)")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    help="repo to measure as `this repo` (default: the one holding this script)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        n = 0                                  # each concept must fire, and a blank doc must not
        t = "\n".join("%s mtime fold drift re-verify wave ownership handoff archive exit 2 "
                      "brief board monitor qoder claude install.sh plugin.json selftest CI" % c
                      for c, _ in CONCEPTS)
        c1 = counts(t)
        for label, _ in CONCEPTS:
            assert c1[label] > 0, "concept %s never matched" % label
            n += 1
        assert all(v == 0 for v in counts("nothing to see here").values())
        print("MATRIXSELFTEST pass=%d fail=0" % n)
        return 0

    rows = []
    for spec in a.doc:
        label, _, path = spec.partition("=")
        if not path or not os.path.isfile(path):
            print("SKIP %s: no such file" % (path or spec))
            continue
        rows.append((label, counts(read(path))))
    mine = counts("\n".join(read(os.path.join(a.root, p))
                            for p in OWN if os.path.isfile(os.path.join(a.root, p))))
    rows.append(("fanout-build (this repo)", mine))

    cols = [c for c, _ in CONCEPTS]
    w = max(len(r[0]) for r in rows) + 2
    print("%-*s%s" % (w, "doc", "".join("%-11s" % c[:10] for c in cols)))
    for label, c in rows:
        print("%-*s%s" % (w, label, "".join("%-11s" % (c[col] or "-") for col in cols)))
    if len(rows) > 1:
        rivals = rows[:-1]
        for col in ZERO_COLS:
            empty = [r[0] for r in rivals if not r[1][col]]
            if len(empty) == len(rivals):
                print("zero in every competitor doc: %s (%d mentions here)" % (col, mine[col]))
        print("METHOD mentions counted in each project's primary doc (SKILL.md/README.md) vs this "
              "repo's docs+scripts. Vocabulary-sensitive: it cannot see an idea a project implements "
              "under different words, and it is not an audit of their source.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
