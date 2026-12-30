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
import shutil
import subprocess
import struct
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
# Importing the docs generators below (to call their caption builder) must not leave a
# tools/__pycache__ in a tree whose publish gate forbids exactly that.
sys.dont_write_bytecode = True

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
       "SKILL.md is %d B (fail over %d B)" % (len((skill or "").encode()), BODY_FAIL))
    ok(len((skill or "").encode()) <= BODY_WARN,
       "SKILL.md is %d B whole-file (budget %d B: the frontmatter is injected every turn too)"
       % (len((skill or "").encode()), BODY_WARN))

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

    # --- the collaborator intake: a probe, a runbook, a form, and a gate on each ----------------
    # None of this is reachable from the engine's own tests, so the gate is what keeps it true:
    # a probe whose legs are not adapter subcommands, a runbook that stopped naming a host, or an
    # issue form with a tab in it all fail here rather than in front of a would-be contributor.
    probe = rd("tools", "host_probe.sh") or ""
    ok(bool(probe), "tools/host_probe.sh exists")
    ok(probe.startswith("#!/usr/bin/env bash"), "tools/host_probe.sh starts with a bash shebang")
    ok("export FANOUT_ANON=1" in probe, "tools/host_probe.sh anonymises every report it prints")
    pl = sorted(set(re.findall(r"^\s*leg (\w+) ", probe, re.M)))
    ok(bool(pl) and set(pl) <= set(HOST_CMDS),
       "every probe leg (%s) is a real hosts.py subcommand" % (",".join(pl) or "none found"))
    ok("PROBE verdict=" in probe and "V=pass" in probe and "V=findings" in probe
       and "verdict=blocked" in probe,
       "tools/host_probe.sh prints one greppable PROBE verdict= line over pass|findings|blocked")
    ok("--live" in probe and "--dry" in probe,
       "tools/host_probe.sh keeps the read-only legs separate from the one that starts a child")

    hsrc = rd("scripts", "hosts.py") or ""
    om = re.search(r"^ORDER = \(([^)]*)\)", hsrc, re.M)
    order = re.findall(r'"([a-z]+)"', om.group(1)) if om else []
    ok(len(order) >= 4, "hosts.py ORDER parses to %s" % (",".join(order) or "?"))
    checklist = rd("references", "host-checklist.md") or ""
    ok(bool(checklist), "references/host-checklist.md exists")
    miss = [h for h in order if ("`%s`" % h) not in checklist]
    ok(not miss, "the runbook covers every adapter host (%s)" % ",".join(miss or ["all"]))
    nocov = [c for c in HOST_CMDS if c not in checklist]
    ok(not nocov, "the runbook documents every leg (%s)" % ",".join(nocov or ["all"]))
    ok("references/host-checklist.md" in (rd("README.md") or ""), "README links the runbook")
    ok("references/host-checklist.md" in (rd("CONTRIBUTING.md") or ""),
       "CONTRIBUTING links the runbook")

    contributing = rd("CONTRIBUTING.md") or ""
    ok(bool(contributing), "CONTRIBUTING.md exists")
    for cmd in ("fan.py selftest", "hosts.py selftest", "watch.py check", "jar.py",
                "host_probe.sh", "check_repo.py", "sync_plugin.py"):
        ok(cmd in contributing, "CONTRIBUTING lists the %s gate" % cmd)
    ok("template=host-report.yml" in contributing + checklist,
       "the contributor docs link the host-report form")

    # GitHub builds the form from YAML and fails silently in the browser on a tab or a nameless
    # field, so the shape is asserted here instead of being discovered by someone trying to file.
    tdir = os.path.join(ROOT, ".github", "ISSUE_TEMPLATE")
    forms = sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []
    for want in ("host-report.yml", "bug-report.yml", "config.yml"):
        ok(want in forms, ".github/ISSUE_TEMPLATE/%s exists" % want)
    for f in forms:
        t = io.open(os.path.join(tdir, f), encoding="utf-8", newline="").read()
        ok("\t" not in t, ".github/ISSUE_TEMPLATE/%s has no tab indentation" % f)
        ok(t.strip() and re.match(r"^[A-Za-z_][A-Za-z0-9_-]*:", t.lstrip()) is not None,
           ".github/ISSUE_TEMPLATE/%s opens with a YAML key" % f)
        if f == "config.yml":
            ok("blank_issues_enabled" in t, "config.yml decides whether a blank issue is allowed")
            continue
        ok(re.search(r"^name:", t, re.M) is not None and re.search(r"^body:", t, re.M) is not None,
           "%s is an issue form (name + body)" % f)
        ok("type: textarea" in t and "validations:" in t, "%s collects a transcript" % f)
        ok("required: true" in t, "%s requires the part that matters" % f)
        # A placeholder that pastes in one of this repo's own commit shas is a claim about mutable
        # history: amend or rewrite main and every issue form starts citing a commit that 404s. The
        # probe prints `git rev-parse --short HEAD`, so the sample shows the field, not a pointer.
        hexy = re.findall(r"repo_sha=([0-9a-f]{7,40})(?=[\s,;)]|$)", t)
        ok(not hexy, "the %s sample does not cite a commit sha a history rewrite could orphan (%s)"
           % (f, ", ".join(hexy)))

    # --- the loop GIF: generated by checked code, animated by the board, sized for a README ------
    gifjs = rd("scripts", "gif.js") or ""
    ok(bool(gifjs), "scripts/gif.js exists")
    ok("process.exit(0)" in gifjs,
       "scripts/gif.js exits on success (an open CDP socket would otherwise hang the generator)")
    ok("FANOUT_MOCK_DELAY" in gifjs and "FANOUT_MOCK_DELAY" in hsrc,
       "the capturer and the test double agree on the one knob that holds a card in the running state")
    ok("transitionDuration" in gifjs and "removeProperty" in gifjs,
       "scripts/gif.js restores the durations it stretches, so a frame cannot be filmed frozen open")
    ok("cardH" in gifjs and "max_height" in gifjs,
       "scripts/gif.js measures the card in every frame and gates the crop on the tallest one, "
       "not on the last one (a running card grows and used to be cut off)")
    ok('if hold and label == "launch":' in hsrc,
       "the mock double holds exactly once, on a launch turn only — a second block doubles --delay")
    if gifjs and shutil.which("node"):
        r = subprocess.run(["node", "--check", os.path.join(ROOT, "scripts", "gif.js")],
                           capture_output=True, text=True)
        ok(r.returncode == 0, "node --check parses scripts/gif.js"
           + ("" if r.returncode == 0 else ": " + (r.stderr or r.stdout).strip()[:180]))
    gen = rd("tools", "make_docs_gif.py") or ""
    ok(bool(gen), "tools/make_docs_gif.py exists")
    ok("timeout=" in gen, "tools/make_docs_gif.py bounds the capture with a timeout")
    ok("FANOUT_ANON" in gen, "tools/make_docs_gif.py sets FANOUT_ANON, so the frames carry no username")
    ok("shutil.rmtree(profile" in gen, "tools/make_docs_gif.py removes the Chrome profile dir it makes")
    ok('"watch.py"), "down"' in gen, "tools/make_docs_gif.py takes the board down in its finally block")
    ok("--stitch-only" in gen and "def stitch(" in gen,
       "tools/make_docs_gif.py can re-cut the loop from kept frames without a browser, so the palette "
       "and width are tunable instead of costing a three-minute film each")
    ok("PYTHONDONTWRITEBYTECODE" in gen and "sys.dont_write_bytecode" in gen,
       "tools/make_docs_gif.py suppresses bytecode for itself and its children, so filming cannot "
       "leave a __pycache__ in the tree this gate publishes")
    gb = os.path.join(ROOT, "docs", "fanout.gif")
    ok(os.path.isfile(gb), "docs/fanout.gif exists — python tools/make_docs_gif.py")
    if os.path.isfile(gb):
        raw = io.open(gb, "rb").read(6)
        kb = os.path.getsize(gb) / 1024.0
        ok(raw == b"GIF89a", "docs/fanout.gif is a GIF89a stream (%r)" % raw)
        ok(60 <= kb <= 1900, "docs/fanout.gif is %.0f KB (a picture, and light enough for a README)" % kb)
    for rel in ("tools/host_probe.sh", "tools/make_docs_gif.py", "scripts/gif.js", "CONTRIBUTING.md"):
        ok(rel in (rd("README.md") or ""), "%s is listed in the README" % rel)

    # --- the why-numbers, the board captions and the run they came from must be one fact -------
    # The README sells the loop with measurements and docs/board-run.png labels its tiles with the
    # same run. Both were hand-written once, which is how a published caption survived a fixture
    # change and said "5 units" over a 7-entry run. Now tools/demo.py measures the run into
    # docs/demo-stats.json, tools/make_docs_images.py builds the captions from it, and this band
    # requires README == demo-stats.json == board_captions(meta) == the engine's own stdout.
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import make_docs_images as mdi                                              # noqa: E402
    dsrc = rd("tools", "demo.py") or ""
    ok('--stats' in dsrc and 'stats_out = os.path.abspath(a.stats)' in dsrc,
       "tools/demo.py writes the committed stats file only when --stats names it, so a CI run on "
       "Linux cannot rewrite an artifact the docs were measured against")
    ok('"captions": caps' in dsrc and "DEMO FAIL the engine never printed" in dsrc,
       "tools/demo.py refuses to write a metadata file whose caption inputs the engine never printed")
    fixture = len(re.findall(r'^    \("(T\d+)",', dsrc, re.M))
    stats = json.loads(rd("docs", "demo-stats.json") or "{}")
    need = ("units", "tasks", "planned_waves", "max_parallel", "model_calls", "seconds", "statuses",
            "host", "fold_bytes", "fold_per_task", "handoff_avg", "handoff_max", "handoff_files",
            "log_lines", "captions")
    miss = [k for k in need if k not in stats]
    ok(not miss, "docs/demo-stats.json carries every key the docs cite (%s)" % (",".join(miss) or "none"))
    pl = (stats.get("captions") or {}).get("plan") or {}
    col = (stats.get("captions") or {}).get("collision") or {}
    redg = (stats.get("captions") or {}).get("red_gate") or {}
    inf = (stats.get("captions") or {}).get("in_flight")
    dr = (stats.get("captions") or {}).get("drift") or []
    stt = stats.get("statuses") or {}
    # structural counts are exact: same fixture, same engine, on any OS
    ok(stats.get("units") == fixture and fixture > 0,
       "demo-stats units=%s equals the %d TASKS entries in tools/demo.py" % (stats.get("units"), fixture))
    ok(int(pl.get("tasks", -1)) == stats.get("units"),
       "the engine's own PLAN line said tasks=%s for a %d-unit fixture" % (pl.get("tasks"), stats.get("units") or 0))
    ok(int(pl.get("waves", -1)) == stats.get("planned_waves"),
       "PLAN waves=%s equals the %s planned wave buckets" % (pl.get("waves"), stats.get("planned_waves")))
    ok(int(pl.get("maxParallel", -1)) == stats.get("max_parallel"),
       "PLAN maxParallel=%s equals run.json maxParallel=%s" % (pl.get("maxParallel"), stats.get("max_parallel")))
    ok(sum(stt.values()) == stats.get("tasks"),
       "statuses %s add up to %s task entries" % (stt, stats.get("tasks")))
    ok(stt.get("blocked", 0) >= 1 and stt.get("failed", 0) >= 1 and stt.get("done", 0) >= 1,
       "the run still shows all three gates: done=%s blocked=%s failed=%s"
       % (stt.get("done"), stt.get("blocked"), stt.get("failed")))
    ok(stats.get("handoff_files") == stats.get("tasks") - stt.get("blocked", 0),
       "%d handoff files for %d entries minus %d parked before dispatch"
       % (stats.get("handoff_files"), stats.get("tasks"), stt.get("blocked", 0)))
    # byte figures are measured, so they are gated as bounds plus internal arithmetic
    ok(stats.get("host") == "mock" and stats.get("model_calls") == 0,
       "the published run is the mock double with zero model calls")
    ok(0 < stats.get("seconds", 1e9) < 180, "the demo run took %.1f s (bound: 180)" % (stats.get("seconds") or 0))
    ok(0 < stats.get("fold_bytes", 0) < 4096, "FOLD.md is %d B (bound: 4 KB)" % (stats.get("fold_bytes") or 0))
    ok(0 < stats.get("handoff_avg", 0) < 512, "a handoff averages %d B (bound: 512)" % (stats.get("handoff_avg") or 0))
    ok(abs(stats.get("fold_per_task", 0) * stats.get("tasks", 0) - stats.get("fold_bytes", 0))
       <= stats.get("tasks", 0), "fold_per_task=%d x tasks=%d reproduces fold_bytes=%d"
       % (stats.get("fold_per_task"), stats.get("tasks"), stats.get("fold_bytes")))
    ok(stats.get("handoff_max", 0) >= stats.get("handoff_avg", 0) > 0,
       "handoff max=%d >= avg=%d" % (stats.get("handoff_max"), stats.get("handoff_avg")))
    ok(str(redg.get("handoff")) == str(stats.get("handoff_max")),
       "the biggest handoff in the run is the red-gate one the README quotes (%s B)" % redg.get("handoff"))
    kb_per_wave = (stats.get("fold_bytes") or 0) / float(stats.get("planned_waves") or 1)
    ok(1024 <= kb_per_wave <= 3072,
       "the fold digest is %.1f KB per wave, which is what the README hero line (%s) promises"
       % (kb_per_wave / 1024, "1-3 KB"))

    cap_src = rd("tools", "make_docs_images.py") or ""
    ok("def board_captions(" in cap_src and "def ceiling_pct(" in cap_src,
       "tools/make_docs_images.py derives the board captions from the run metadata")
    ok("board_captions(" in cap_src.split("def composite(")[0] or "caps = board_captions(" in cap_src,
       "the composite call site passes derived captions, not literals")
    ok(not re.search(r'"\d \u00b7 planned: \d+ units', cap_src)
       and '"2 \u00b7 wave 0 in flight: 3/3 budget' not in cap_src,
       "no hand-typed caption string survives in tools/make_docs_images.py")
    caps = mdi.board_captions(stats, mdi.ceiling_pct(mdi.HERE))
    ok([n for n, _c in caps] == ["board-ready.png", "board-wave0.png", "board-drift.png", "board-final.png"],
       "the four captions sit over the four frames demo.py photographs: %s" % [n for n, _ in caps])
    ok(all(len(c) <= 66 for _n, c in caps),
       "every caption fits its tile: longest is %d chars" % max(len(c) for _n, c in caps))
    # the two facts the README's third bullet turns into prose, straight off the engine's own line
    ok(redg.get("status") == "partial" and redg.get("verify") == "fail",
       "the red gate really printed status=%s verify=%s, which is what the why section says"
       % (redg.get("status"), redg.get("verify")))
    ok(bool(dr) and bool(col.get("b")) and bool(inf),
       "no caption input fell back to a placeholder: drift=%s collision=%s in_flight=%s"
       % (dr, col.get("b"), inf))
    c1, c2, c3, c4 = [c for _n, c in caps]
    ok("%s units" % stats.get("units") in c1 and "%s waves" % pl.get("waves") in c1
       and col.get("b", "?") in c1 and col.get("file", "?") in c1,
       "caption 1 carries the fixture's own split: %s" % c1)
    ok("%s/%s slots" % (inf, pl.get("maxParallel")) in c2,
       "caption 2 counts the workers the demo launched against the budget the run was init'd with: %s" % c2)
    ok(all(t in c3 for t in dr), "caption 3 names the task DRIFT caught (%s): %s" % (",".join(dr), c3))
    ok("%s done" % stt.get("done") in c4 and "%s red gate (%s)" % (stt.get("failed"), redg.get("TASK")) in c4
       and "%s parked (%s)" % (stt.get("blocked"), col.get("b")) in c4,
       "caption 4 closes on the run's own statuses: %s" % c4)
    watch_src = rd("scripts", "watch.py") or ""
    cap_pct = mdi.ceiling_pct(mdi.HERE)
    # watch.py writes the ceiling as a float literal inside the expression, so both spellings are
    # accepted — but the parse has to be the one that produced the number, never the fallback.
    spell = ("(%s - floor)" % cap_pct, "(%s.0 - floor)" % cap_pct)
    ok(cap_pct == 97 and any(x in watch_src for x in spell)
       and re.search(r"pct = floor \+ \((\d+(?:\.\d+)?) - floor\)", watch_src),
       "the %d%% ceiling in caption 2 is parsed from watch.py's ramp expression, not typed here" % cap_pct)
    ok(str(cap_pct) in c2, "caption 2 prints the ceiling it read out of scripts/watch.py")

    why = re.search(r"^## Why this exists\n(.*?)\n## ", rd("README.md") or "", re.S | re.M)
    ok(bool(why), "README.md has a ## Why this exists section")
    w = why.group(1) if why else ""
    for want in ("%s task entries" % stats.get("tasks"), "%s planned units" % stats.get("units"),
                 "%s dependency waves" % pl.get("waves"), "--max-parallel %s" % pl.get("maxParallel"),
                 "%d worker handoffs" % stats.get("handoff_files"), "zero model calls",
                 col.get("b", "?"), col.get("file", "?"), redg.get("TASK", "?"), "bounded snapshot"):
        ok(want in w, "the why section states %r, which docs/demo-stats.json backs exactly" % want)

    def cited(pat, want, label, band=0.20):
        """A number the README states, compared to the measurement it quotes. Structural claims above
        are matched verbatim; bytes and wall clock are not, because docs/demo-stats.json is one box's
        run (FOLD.md carries paths, so a Linux FOLD.md measured 3,696 B against 3,899 B, and the same
        loop took 4.9 s on an ubuntu runner against 35 s here). A band still catches a stale or invented
        figure — 46% off fails — while letting the docs survive a refresh on other hardware."""
        m = re.search(pat, w)
        got = float(m.group(1).replace(",", "")) if m else -1
        ok(got > 0 and abs(got - want) <= max(band * float(want), 1),
           "the why section's %s is %s, docs/demo-stats.json measured %s (+/-%d%%)"
           % (label, got if got > 0 else "absent", want, band * 100))

    cited(r"one ([\d,]+)-byte `FOLD\.md`", stats.get("fold_bytes", 0), "FOLD.md size")
    cited(r"([\d,]+) bytes per task", stats.get("fold_per_task", 0), "fold bytes per task")
    cited(r"([\d,]+) bytes each handoff", stats.get("handoff_avg", 0), "average handoff size")
    cited(r"a ([\d,]+)-byte handoff", int(redg.get("handoff", 0) or 0), "the red gate's handoff")
    # Wall clock is the one figure that is not even stable on one box (the same --no-shots run
    # measured 35.2 s then 18.6 s here, because the mock double's children are process-bound), so the
    # README states it as a bound on both platforms and the gate checks the bound, not the number.
    ok("under a minute on the author" in w and float(stats.get("seconds") or 1e9) < 180,
       "the why section says under a minute (measured %.1f s, bound 180)" % (stats.get("seconds") or 0))
    run_secs = re.search(r"(\d+\.?\d*) s on (?:a|an) [^.]*ubuntu", w)
    ok(bool(run_secs) and 0 < float(run_secs.group(1)) < 60,
       "the why section quotes a runner timing under the 60 s bound CI re-measures on every push")
    ok("references/api.md" in w, "the why section points at the read-window contract")
    ok("## Why this exists" in (rd("README.md") or "") and
       (rd("README.md") or "").index("## Why this exists") < (rd("README.md") or "").index("## How a run unfolds"),
       "the why section sits above the pictures, where a reader decides whether to stay")
    api = rd("references", "api.md") or ""
    ok("turnLimit" in api and "Defaults to 5" in api and "maxOutputCharsPerItem" in api
       and "Defaults to 2000" in api,
       "references/api.md documents the read window the why section quotes, from the live schema")
    ok("may be truncated" in api, "references/api.md quotes the truncation sentence")
    ok("demo-stats.json" in (rd("README.md") or ""), "docs/demo-stats.json is linked from the README")
    # And the CI step that re-measures the run has to be replayable, not green-by-accident on one
    # shell: it once wrote /tmp/ci-stats.json, which MSYS rewrites in argv but not inside a heredoc,
    # so the step passed on the Linux runner and failed the first time it was run locally.
    wf = rd(".github", "workflows", "checks.yml") or ""
    step = "- name: Test-sample run" + wf.split("- name: Test-sample run", 1)[-1].split("\n      - name:")[0]
    # comments are prose about the paths, so the gate reads only the commands
    step = "\n".join(l for l in step.splitlines() if not l.strip().startswith("#"))
    ok("fail-fast: false" in wf,
       "CI runs every python leg to its own end, so a 3.11 failure cannot hide a 3.13 result")
    ok("--no-shots" in step and "--stats out/ci-stats.json" in step,
       "the CI demo step skips the browser and writes its measurements to a copy, not the committed file")
    ok("/tmp" not in step,
       "the CI demo step keeps its scratch files under out/ so the exact step replays in a Git Bash shell")
    ok("DEMO_SHAPE" in step and "DEMOBOUND" in step,
       "the CI demo step prints its own shape and timing verdicts, so a green run is evidence and not luck")

    # --- the front page stays a front page -------------------------------------------------
    # The README grew to 448 lines / 4,697 words of case study, which is nine times openai/codex's
    # README and three times playwright's: a reader had to finish an essay before meeting a command.
    # The prose moved to references/why.md and references/walkthrough.md, and these gates are what
    # keep it moved — measured against the cohort census, not against taste.
    rlines = (rd("README.md") or "").splitlines()
    rbody = [l for l in rlines if not l.strip().startswith("<!--")]
    words = len(re.findall(r"[A-Za-z']+", " ".join(rbody)))
    fences = [i + 1 for i, l in enumerate(rlines) if l.strip().startswith("```")]
    embeds = [i + 1 for i, l in enumerate(rlines) if l.strip().startswith("![")]
    ok(len(rlines) <= 260, "the README is %d lines (cap 260: a front page, not a paper)" % len(rlines))
    ok(words <= 2600, "the README is %d words (cap 2600; codex 519, vite 442, playwright 1453)" % words)
    ok(fences and fences[0] <= 40,
       "the README's first command block is at line %s (cap 40: copy-paste before reading)"
       % (fences[0] if fences else "never"))
    ok(embeds and fences and embeds[0] < fences[0],
       "the README shows a picture (line %d) before it shows a command (line %s)"
       % (embeds[0] if embeds else 0, fences[0] if fences else 0))
    ok(len(embeds) >= 4, "the README carries %d embedded frames, not a wall of prose" % len(embeds))
    rtxt = rd("README.md") or ""
    ok("## Three commands" in rtxt and rtxt.index("## Three commands") < rtxt.index("## Why this exists"),
       "the README leads with the three-command start, ahead of the argument for it")
    # A heading may not advertise a figure nothing measures. `## Sixty seconds` was true — install 1.2 s
    # plus init 0.25 s, three reps, a scratch HOME outside the source tree — but it was the only number on
    # the front page with no gate behind it, and it promised wall clock to a reader whose real cost is the
    # agent's first turn, not the shell's. The lead section is now named for what a gate can count.
    heads = [l[3:].strip() for l in rlines if l.startswith("## ")]
    NUM = re.compile(r"\b\d+\b|\b(?:seconds?|secs?|minutes?|mins?|dozens?|one|two|three|four|five|"
                     r"six|seven|eight|nine|ten)\b", re.I)
    timed = [h for h in heads if NUM.search(h) and h != "Three commands"]
    ok(not timed, "no README heading carries a number its gates do not count (%s)" % ", ".join(timed))
    if fences and len(fences) >= 2:
        block = [l for l in rlines[fences[0]:fences[1]]
                 if l.strip() and not l.strip().startswith(("#", "```"))]
        ok(len(block) == 3, "the lead block is %d command lines, which is what its heading counts" % len(block))
    for rel in ("references/why.md", "references/walkthrough.md"):
        ok(bool(rd(*rel.split("/"))), "%s exists — the case study the README no longer carries" % rel)
        ok(rel in rtxt, "%s is linked from the README" % rel)
    whyref = rd("references", "why.md") or ""
    for want in ("demo-meta.json", "board_captions(meta)", "3,696", "±20%", "DEMO_SHAPE"):
        ok(want in whyref, "references/why.md still documents the audit hop %r" % want)
    walk = rd("references", "walkthrough.md") or ""
    ok("COLLISION: T01 owns src/store.py" in walk and "FOLD REFUSED" in walk
       and "FANOUT_MOCK_DELAY" in walk,
       "references/walkthrough.md carries the verbatim refusals and the GIF's hold knob")
    # the banner is the one docs image no script draws, so its provenance is a file and a gate
    bb = os.path.join(ROOT, "docs", "banner.png")
    ok(os.path.isfile(bb), "docs/banner.png exists — the repo header art")
    if os.path.isfile(bb):
        kb = os.path.getsize(bb) / 1024.0
        ok(20 <= kb <= 900, "docs/banner.png is %.0f KB (a header, not a 2 MB download)" % kb)
        ok("Illustration" in (rtxt.splitlines()[2] if len(rlines) > 2 else ""),
           "the banner's alt text says it is an illustration, so nobody reads it as a screenshot")
    bp = rd("docs", "banner-prompt.md") or ""
    ok("ImageGen" in bp and "#3fe0d5" in bp and "LANCZOS" in bp,
       "docs/banner-prompt.md keeps the generator, the board's own palette and the resize recipe")

    # GitHub renders a link-share card at 1200x630 and caps the upload at 1 MB, and there is no REST
    # route for it (verified 2026-12-30: GET/POST/PUT/PATCH /repos/{owner}/{repo}/social_preview all
    # answer 404 with admin rights on the repo, and the string is absent from
    # docs.github.com/en/rest/repos/repos.md) — so the artifact ships in the repo and a human uploads it.
    sp = os.path.join(ROOT, "docs", "social-preview.png")
    ok(os.path.isfile(sp), "docs/social-preview.png exists — the card a shared link renders")
    if os.path.isfile(sp):
        raw = open(sp, "rb").read()
        wh = struct.unpack(">II", raw[16:24]) if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) > 24 else (0, 0)
        ok(wh == (1200, 630), "docs/social-preview.png is %dx%d (GitHub's card is 1200x630)" % wh)
        ok(len(raw) <= 1024 * 1024, "docs/social-preview.png is %.0f KB (GitHub caps the upload at 1 MB)"
           % (len(raw) / 1024.0))
        ok(os.path.getsize(os.path.join(ROOT, "docs", "banner.png")) >= len(raw),
           "the card is a crop of the banner, not a second render of it")
        ok("social-preview" in bp, "docs/banner-prompt.md documents the crop and where the upload goes")

    # --- port docs, and the plugin mirror holding every piece (a wholly missing file, not drift)
    for rel in ("references/hosts.md", "references/host-facts.md",
                "tools/install.sh", "tools/install.ps1"):
        ok(os.path.isfile(os.path.join(ROOT, *rel.split("/"))), "%s exists" % rel)
    for sub, keep in (("references", ".md"), ("scripts", None)):
        d = os.path.join(ROOT, sub)
        mirror = os.path.join(ROOT, "plugin", "skills", NAME, sub)
        # sync_plugin.pairs() walks with __pycache__ pruned, so the mirror is not supposed to carry
        # one; the tree gate above is what catches a stray build artefact in a checkout.
        names = [f for f in sorted(os.listdir(d)) if f != "__pycache__"] if os.path.isdir(d) else []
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
    ok("host_probe.sh" in ci and "PROBE verdict=pass" in ci,
       "CI runs the same host probe a collaborator is asked to run")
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

    # --- the count the docs advertise is this gate's own, so it cannot go stale -----------
    n0 = len(oks)
    for f in ("README.md", "CONTRIBUTING.md"):
        m = re.search(r"REPO\s+pass=(\d+)", rd(f) or "")
        ok(m is not None and int(m.group(1)) == n0 + 2,
           "%s advertises REPO pass=%s, but the gate now has %d passes — update the docs"
           % (f, m.group(1) if m else "absent", n0 + 2))

    print("REPO pass=%d fail=%d" % (len(oks), len(fails)))
    for f in fails:
        print("  FAIL " + f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
