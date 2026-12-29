#!/usr/bin/env python3
"""check_repo.py — the publish gate for this repo. Exit 0 = safe to push.

    python tools/check_repo.py

Checks the Agent Skills frontmatter contract, that every relative link in the docs
resolves, that no file carries a machine-local absolute path or a personal name, that
the plugin manifests parse and agree with the skill, and that plugin/skills/ is a
byte-identical copy of the root skill.

For the multi-host port it also asserts: `scripts/hosts.py` exists, parses and registers
the frozen eight-subcommand adapter surface; the port docs exist and are mirrored into the
plugin copy; both plugin manifests carry one semver version; CI runs the adapter selftest,
the mock-host loop and the installer dry run without reaching for a host binary; and the
machine-local-path scan covers .md/.py/.json/.yml/.sh/.ps1 rather than the docs alone.
"""
import ast
import io
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "fanout-build"
ALLOWED_KEYS = {"name", "description", "license", "allowed-tools", "metadata", "version"}
BODY_WARN, BODY_FAIL = 16 * 1024, 40 * 1024
# `[Uu]` instead of `Users` keeps `(?i)` semantics while stopping this pattern from matching
# its own source line, which the widened scan below would otherwise report as a leak.
LEAK = re.compile(r"(?i)(?:[a-z]:[/\\]{1,2}(?:users|documents|home)[/\\]|/home/[a-z]+/|~?/[Uu]sers/)")
TWO_DASH = re.compile("--[a-z][A-Za-z0-9_-]+")
BIN_TOKENS = ("claude", "grok", "agent", "cursor-agent", "qoder")
HOST_CMDS = ("detect", "verify", "build", "launch", "reap", "chase", "stop", "selftest")
SRC_EXT = (".md", ".py", ".json", ".yml", ".sh", ".ps1")
# a pointer at the repo's own installer; it must be written relative to the repo root
FAN_FLAGS = {"--root", "--run", "--task", "--force", "--text", "--name"}
GENERIC_FLAGS = {"-p", "-o", "-q", "-r", "-c", "-i", "-n", "-v", "-h", "--help", "--json", "--yes", "--dry-run"}
INSTALL_REF = re.compile(r"\S*tools[/\\]install\.(?:sh|ps1)\S*")
fails = []
oks = []


def ok(cond, msg):
    (oks if cond else fails).append(msg)


def rd(*parts):
    p = os.path.join(ROOT, *parts)
    return io.open(p, encoding="utf-8").read() if os.path.isfile(p) else None


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text or "", re.S)
    return m.group(1) if m else None


def docs():
    out = []
    for base in ("", "references"):
        d = os.path.join(ROOT, base)
        for f in sorted(os.listdir(d)):
            if f.endswith(".md"):
                out.append((os.path.join(base, f), io.open(os.path.join(d, f), encoding="utf-8").read()))
    return out


def published():
    """Every (rel, text) pair the repo ships, across all file types the publish gate covers."""
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        # `out/` is gitignored scratch: a demo run carries the author's absolute paths by design,
        # and the gate scans what ships, not what a `tools/demo.py` call leaves behind.
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", ".fanout", "out")]
        for f in sorted(filenames):
            if not f.endswith(SRC_EXT):
                continue
            p = os.path.join(dirpath, f)
            rel = os.path.relpath(p, ROOT).replace("\\", "/")
            try:
                out.append((rel, io.open(p, encoding="utf-8", newline="").read()))
            except (OSError, UnicodeDecodeError) as e:                 # noqa: PERF203
                out.append((rel, e))
    return out


def main():
    skill = rd("SKILL.md")
    ok(skill is not None, "SKILL.md exists at the repo root")
    fm = frontmatter(skill)
    ok(fm is not None, "SKILL.md opens with a --- frontmatter block")
    if fm:
        keys = re.findall(r"^([A-Za-z][A-Za-z0-9-]*):", fm, re.M)
        ok(set(keys) <= ALLOWED_KEYS, "frontmatter keys %s are all spec fields" % keys)
        name = (re.search(r"^name:\s*(.+)$", fm, re.M) or [None, ""])[1].strip()
        ok(bool(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)) and len(name) <= 64,
           "name '%s' is lowercase words + hyphens, <=64 chars" % name)
        ok(name == NAME, "name matches the folder name Qoder registers")
        desc = re.search(r"^description:\s*(.+)$", fm, re.M)
        desc = desc.group(1).strip() if desc else ""
        ok(1 <= len(desc) <= 1024, "description is %d chars (<=1024)" % len(desc))
        ok(re.search(r"\b(use|when|for)\b", desc, re.I) is not None,
           "description states when to use the skill")
    ok(len((skill or "").encode()) <= BODY_FAIL,
       "SKILL.md body is %d B (fail over %d B)" % (len((skill or "").encode()), BODY_FAIL))
    ok(len((skill or "").encode()) <= BODY_WARN,
       "SKILL.md body is %d B (warn over %d B)" % (len((skill or "").encode()), BODY_WARN))

    for rel, text in docs():
        for m in re.finditer(r"\]\(([^)\s]+)\)", text):
            t = m.group(1)
            if t.startswith(("http://", "https://", "#", "mailto:")):
                continue
            ok(not t.startswith("file://"), "%s: no file:// link (%s)" % (rel, t))
            target = os.path.join(ROOT, os.path.dirname(rel), t.split("#")[0])
            ok(os.path.exists(target), "%s: link %s resolves" % (rel, t))
        for bad in LEAK.findall(text):
            fails.append("%s: machine-local path %r" % (rel, bad))
        ok("TODO" not in text, "%s: no TODO markers" % rel)

    for rel in (".claude-plugin/marketplace.json", "plugin/.claude-plugin/plugin.json",
                "plugin/.codex-plugin/plugin.json"):
        raw = rd(*rel.split("/"))
        try:
            data = json.loads(raw or "")
            ok(True, "%s parses" % rel)
        except Exception as e:                                    # noqa: BLE001
            ok(False, "%s: %s" % (rel, e))
            continue
        ok(data.get("name") == NAME, "%s: name == %s" % (rel, NAME))
        if rel != ".claude-plugin/marketplace.json":
            ok(data.get("skills") == "./skills/", "%s: skills dir is ./skills/" % rel)
            ok(bool(re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("version")))),
               "%s: version is semver (%s)" % (rel, data.get("version")))
    mk = json.loads(rd(".claude-plugin", "marketplace.json") or "{}")
    src = (mk.get("plugins") or [{}])[0].get("source")
    ok(src == "./plugin" and os.path.isfile(os.path.join(ROOT, "plugin", ".claude-plugin", "plugin.json")),
       "marketplace source %s has a plugin manifest" % src)
    mdesc = (mk.get("plugins") or [{}])[0].get("description", "")
    ok(len(mdesc) <= 200, "marketplace plugin description is %d chars" % len(mdesc))

    for rel in ("README.md", "LICENSE", ".gitignore"):
        ok(os.path.isfile(os.path.join(ROOT, rel)), "%s exists" % rel)
    ok(os.path.isfile(os.path.join(ROOT, ".github", "workflows", "checks.yml")), "CI workflow exists")
    for junk in ("__pycache__",):
        found = [os.path.join(dp, d) for dp, dn, _ in os.walk(ROOT) for d in dn if d == junk]
        ok(not found, "no %s in the tree" % junk)

    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "sync_plugin.py"), "--check"],
                       capture_output=True, text=True)
    ok(r.returncode == 0, "plugin copy matches the root (%s)" % (r.stdout.strip().splitlines() or ["?"])[0])

    # --- host adapter surface: Interface A is frozen, CI and the installers depend on it ---
    hosts_src = rd("scripts", "hosts.py")
    ok(hosts_src is not None, "scripts/hosts.py exists")
    if hosts_src:
        try:
            ast.parse(hosts_src, filename="scripts/hosts.py")
            ok(True, "scripts/hosts.py parses")
        except SyntaxError as e:
            ok(False, "scripts/hosts.py: %s" % e)
        for sub in HOST_CMDS:
            ok(re.search(r"add_parser\(\s*[\"']%s[\"']" % sub, hosts_src) is not None,
               "scripts/hosts.py registers the %s subcommand" % sub)
        order = re.search(r"^ORDER\s*=\s*\(([^)]*)\)", hosts_src, re.M)
        ok(order is not None and all('"%s"' % h in order.group(1)
                                     for h in ("qoder", "qodercli", "claude", "cursor", "mock")),
           "scripts/hosts.py ORDER carries the five hosts")

    # --- docs may not attribute a subcommand or flag to hosts.py that the code lacks ------
    # watch.py check only reads the board slice of SKILL.md, so without this an invented
    # `hosts.py --frobnicate` in a runbook would pass every gate in the repo.
    if hosts_src:
        h_cmds = set(re.findall(r"add_parser\(\s*[\"'](\w+)[\"']", hosts_src))
        h_opts = set(re.findall(r"add_argument\(\s*[\"'](--[\w-]+)[\"']", hosts_src))
        # every quoted --flag in the source: the adapter's own argparse surface plus the vendor
        # flags it is allowed to emit, which live in the HOSTS table rather than in add_argument.
        h_all = h_cmds | h_opts | set(re.findall(r"[\"'](--[\w-]+)[\"']", hosts_src))
        spans = []
        for rel in ("SKILL.md", "references/hosts.md", "references/host-facts.md",
                    "references/prior-art.md", "README.md", "AGENTS.md"):
            text = rd(*rel.split("/")) or ""
            # a command is only ever written inside backticks or a fenced block, so the scan is
            # scoped to those; prose about "hosts.py equivalents" or a vendor flag named next to
            # the word hosts.py is not an invocation claim and must not fail the gate.
            for line in re.findall(r"`([^`\n]+)`", text):
                spans.append((rel, line))
            for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S):
                spans.extend((rel, ln) for ln in block.splitlines())
        bad_cmd, bad_opt, bad_host = [], [], []
        for rel, span in spans:
            for word in re.findall(r"hosts\.py[\"']?\s+([a-z][a-z-]{2,})", span):
                if word not in h_cmds:
                    bad_cmd.append("%s: hosts.py %s" % (rel, word))
            if "hosts.py" in span:
                # a shell comment on a command line is prose about the host's own flags
                # (e.g. `verify --host qodercli   # --max-turns MISSING`), not an argument list
                args = re.split(r"\s+#", span, maxsplit=1)[0]
                for flag in TWO_DASH.findall(args):
                    if flag not in h_opts and flag not in FAN_FLAGS:
                        bad_opt.append("%s: %s" % (rel, flag))
            head = span.strip().split()[:1]
            if not head or head[0] not in BIN_TOKENS or rel == "references/host-facts.md":
                continue            # the ledger is a citation list: vendor flags hosts.py may lack
            for flag in re.findall(r"(?<!\w)-{1,2}[\w][\w-]*", span.strip()[len(head[0]):]):
                if flag not in h_all and flag not in GENERIC_FLAGS:
                    bad_host.append("%s: %s %s" % (rel, head[0], flag))
        ok(not bad_cmd, "no doc names a hosts.py subcommand the parser lacks (%s)"
           % "; ".join(sorted(set(bad_cmd))[:3]))
        ok(not bad_opt, "no doc emits a hosts.py flag argparse lacks (%s)"
           % "; ".join(sorted(set(bad_opt))[:3]))
        ok(not bad_host, "every host CLI flag in a doc code span is in hosts.py (%s)"
           % "; ".join(sorted(set(bad_host))[:3]))

        # --- the docs promise plan *refuses* an overlapping split, so the code must exit ----
        cp = re.search(r"def cmd_plan\(a\):(.*?)\ndef ", rd("scripts", "fan.py") or "", re.S)
        plan_body = cp.group(1) if cp else ""
        claims = bool(re.search(r"refuses overlapping ownership", rd("SKILL.md") or ""))
        ok(bool(plan_body), "scripts/fan.py defines cmd_plan")
        ok(not claims or ("COLLISION" in plan_body and "sys.exit(1)" in plan_body.split("COLLISION")[-1]),
           "SKILL.md says plan refuses overlapping ownership and cmd_plan exits 1 on COLLISION")

        # --- `--kind` values written next to fan.py must come from its template table --------
        # watch.py emit uses its own vocabulary (attention/partial/…), so only spans that name
        # fan.py are scanned. The choices live in BRIEF_TEMPLATES, not in a KINDS tuple.
        fan_src = rd("scripts", "fan.py") or ""
        block = re.search(r"^BRIEF_TEMPLATES\s*=\s*\{(.*?)\}", fan_src, re.M | re.S)
        kinds = set(re.findall(r"[\"'](\w+)[\"']\s*:", block.group(1))) if block else set()
        ok(bool(kinds), "scripts/fan.py declares BRIEF_TEMPLATES keys to check docs against (%s)"
           % ",".join(sorted(kinds)))
        bad_kind = []
        for rel, span in spans:
            if "fan.py" not in span:
                continue
            for val in re.findall(r"--kind[= ]([a-z][a-z-]*)", span):
                if val not in kinds:
                    bad_kind.append("%s: --kind %s" % (rel, val))
        ok(not bad_kind, "no port doc uses a fan.py --kind outside BRIEF_TEMPLATES (%s)"
           % "; ".join(sorted(set(bad_kind))[:3]))

    # --- the README pictures ship as files, so a broken link is a broken deliverable -----------
    # A `![...](docs/x.png)` that resolves to nothing renders as alt text on GitHub and nobody
    # notices until the repo is public, so the gate checks the bytes are there and big enough.
    MIN_IMG = 20_000
    refs = []
    for rel, text in docs():
        for m in re.finditer(r"!\[([^\]]*)\]\(([^)\s]+)\)", text):
            alt, tgt = m.group(1).strip(), m.group(2)
            refs.append((rel, tgt))
            ok(bool(alt), "%s: image %s carries alt text" % (rel, tgt))
            ok("://" not in tgt, "%s: image %s is a repo file, not a hotlink" % (rel, tgt))
            path = os.path.join(ROOT, *tgt.split("/"))
            size = os.path.getsize(path) if os.path.isfile(path) else 0
            ok(size >= MIN_IMG, "%s: %s is %d B (min %d) — python tools/make_docs_images.py"
               % (rel, tgt, size, MIN_IMG))
    ok(len(refs) >= 3, "%d embedded pictures in the docs" % len(refs))
    for name in ("unfold.svg", "unfold.png", "timeline.svg", "timeline.png", "board-run.png"):
        ok(os.path.isfile(os.path.join(ROOT, "docs", name)), "docs/%s exists" % name)
    for rel in ("tools/demo.py", "tools/make_docs_images.py"):
        ok(os.path.isfile(os.path.join(ROOT, *rel.split("/"))), "%s exists" % rel)
        ok(rel in (rd("README.md") or ""), "%s is listed in the README layout" % rel)
    # the published frames are only anonymous if the code that drew them said so
    ok('FANOUT_ANON' in (rd("tools", "demo.py") or ""),
       "tools/demo.py sets FANOUT_ANON, so docs/*.png cannot carry a username")
    ok("FANOUT_ANON" in (rd("references", "monitor.md") or ""),
       "references/monitor.md documents FANOUT_ANON")

    # --- a capture tool that leaves its browser profile in TEMP is a leak with a gate on it -----
    snap_src = rd("scripts", "snap.py") or ""
    ok("shutil.rmtree(profile" in snap_src,
       "scripts/snap.py removes the Chrome profile dir it makes")
    ok("pid_alive" in (rd("scripts", "hosts.py") or "") and 'state != \"Z\"' in (rd("scripts", "hosts.py") or ""),
       "scripts/hosts.py treats an unreaped zombie as not alive (the Linux liveness trap)")

    # --- port docs, and the plugin mirror holding every piece (a wholly missing file, not drift)
    for rel in ("references/hosts.md", "references/host-facts.md",
                "tools/install.sh", "tools/install.ps1"):
        ok(os.path.isfile(os.path.join(ROOT, *rel.split("/"))), "%s exists" % rel)
    for sub, keep in (("references", ".md"), ("scripts", None)):
        d = os.path.join(ROOT, sub)
        mirror = os.path.join(ROOT, "plugin", "skills", NAME, sub)
        names = [f for f in sorted(os.listdir(d))] if os.path.isdir(d) else []
        for f in names:
            if keep and not f.endswith(keep):
                continue
            ok(os.path.isfile(os.path.join(mirror, f)), "plugin mirror carries %s/%s" % (sub, f))

    # --- the two plugin manifests must move together -------------------------------------
    vers = {}
    for rel in ("plugin/.claude-plugin/plugin.json", "plugin/.codex-plugin/plugin.json"):
        try:
            vers[rel] = str(json.loads(rd(*rel.split("/")) or "{}").get("version"))
        except Exception as e:                                            # noqa: BLE001
            vers[rel] = "unreadable(%s)" % e
    vals = sorted(set(vers.values()))
    ok(len(vals) == 1 and re.fullmatch(r"\d+\.\d+\.\d+", vals[0]) is not None,
       "both plugin manifests carry one semver version (%s)" % ",".join(vals))

    # --- CI wiring for the port, and CI must not reach for a host binary ------------------
    ci = rd(".github", "workflows", "checks.yml") or ""
    ok("hosts.py selftest" in ci, "CI runs hosts.py selftest")
    ok("--host mock" in ci, "CI runs the mock-host loop")
    ok("install.sh" in ci, "CI runs the installer dry run")
    ok(not re.search(r"(?i)(npm i|npm install|brew install|choco install|irm |curl [^\n]*\| *(ba)?sh)"
                     r"[^\n]*(claude|grok|cursor|qoder)", ci),
       "CI installs no host binary")

    # --- the leak scan, widened from the docs to every published file type ----------------
    before, files = len(fails), published()
    for rel, text in files:
        if isinstance(text, BaseException):
            ok(False, "%s: unreadable (%s)" % (rel, text))
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for bad in LEAK.findall(line):
                ok(False, "%s:%d: machine-local path %r" % (rel, lineno, bad))
            for m in INSTALL_REF.finditer(line):
                tok = m.group(0).strip("\"'`(),.;")
                if "://" in tok:
                    continue                       # a vendor URL, not a pointer at this repo's script
                if re.match(r"^(?:[A-Za-z]:[/\\]|[/~$])", tok):
                    ok(False, "%s:%d: absolute installer reference %r" % (rel, lineno, tok))
    ok(len(fails) == before, "%d published files carry no machine-local path" % len(files))

    print("REPO pass=%d fail=%d" % (len(oks), len(fails)))
    for f in fails:
        print("  FAIL " + f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
