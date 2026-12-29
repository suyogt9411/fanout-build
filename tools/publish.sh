#!/usr/bin/env bash
# publish.sh — gate the repo, then make it a git repo and print the push steps.
#
#   bash tools/publish.sh --dry-run    # run every gate, change nothing
#   bash tools/publish.sh              # gates + git init + first commit (no network)
#
# This script never contacts GitHub and never pushes. Creating the remote repo is a
# human action (github.com/new, or `gh repo create` if you have the gh CLI).
set -euo pipefail
cd "$(dirname "$0")/.."

MODE="${1:-}"
HANDLE="${HANDLE:-}"          # e.g. HANDLE=octocat bash tools/publish.sh
REPO="${REPO:-fanout-build}"
PY="${PYTHON:-python}"

# The commit identity is the repo's, not the machine's: a global config often carries a personal
# email, and a public repo's history is the worst place to publish it. With a handle set, the
# GitHub noreply address is the default; GIT_AUTHOR_EMAIL still wins.
# Prefer GitHub's canonical noreply form, `<id>+<login>@users.noreply.github.com`: it is anchored to
# the numeric user id, so it survives a rename. The bare `<login>@...` form does not — a renamed
# account stops matching the commits it authored under the old login, and they render unlinked.
# Pass GH_ID=123456789 to get the durable address; this script never contacts GitHub, so it cannot
# look the id up itself.
if [ -n "$HANDLE" ]; then
  EMAIL="${GIT_AUTHOR_EMAIL:-${GH_ID:+$GH_ID+}$HANDLE@users.noreply.github.com}"
  NAME="${GIT_AUTHOR_NAME:-$HANDLE}"
else
  EMAIL="${GIT_AUTHOR_EMAIL:-$(git config user.email 2>/dev/null || echo unknown@example.com)}"
  NAME="${GIT_AUTHOR_NAME:-$(git config user.name 2>/dev/null || echo unknown)}"
fi
VERSION="$("$PY" -c "import json,io;print(json.load(io.open('plugin/.claude-plugin/plugin.json',encoding='utf-8'))['version'])" 2>/dev/null || echo 0.0.0)"

echo "== gates =="
"$PY" -I scripts/fan.py selftest     | tail -1
"$PY" -I scripts/watch.py check      | tail -1
"$PY" -I scripts/jar.py              | tail -1
"$PY" tools/sync_plugin.py --check   | tail -1
"$PY" tools/check_repo.py            | tail -1

if [ "$MODE" = "--dry-run" ]; then
  echo; echo "dry run: nothing written, nothing committed"; exit 0
fi

if [ -n "$HANDLE" ]; then
  echo "== setting the handle to $HANDLE =="
  grep -rl "your-handle" --include="*.md" --include="*.json" . \
    | while read -r f; do
        sed -i "s#your-handle#$HANDLE#g" "$f"
      done
else
  echo "!! HANDLE not set: the README and manifests still say 'your-handle'."
fi

echo "== git =="
if [ ! -d .git ]; then
  git init -q -b main
  git add -A
  git -c user.name="$NAME" -c user.email="$EMAIL" commit -q -F - <<MSG
fanout-build $VERSION: fan a large task across short-lived sessions

The skill (SKILL.md), the engine (scripts/fan.py: 20 subcommands, 60-assertion
selftest), the host adapter (scripts/hosts.py: qoder / qodercli / claude / cursor /
mock, 353 assertions), the monitor board (scripts/watch.py + monitor.html, 66
docs-vs-code assertions) and its audits (jar.py contrast, snap.py capture,
motion.js animation), the references, the Claude Code + Codex plugin manifests, the
installers, the repo gate (tools/check_repo.py) and CI.

docs/unfold.png, docs/timeline.png and docs/board-run.png are drawn from a real run
of the loop on a test sample (tools/demo.py, mock host, zero model calls): 7 units,
3 waves, peak concurrency 3 against --max-parallel 3, and the three refusals the run
asserts — an overlapping split refused by plan, a red --verify demoting a DONE claim
to partial, and a DRIFT fold that leaves FOLD.md untouched.

Fixes folded in with this first commit:
- monitor.html:599 had a nested quote inside an inline <script>, so the served board
  threw a SyntaxError and rendered nothing in any browser. Fixed, and watch.py check
  now runs node --check over the board script so a broken page cannot ship again.
- fan.py doctor failed a run over a missing handoff for a task that was parked before
  dispatch; only a task that actually ran owes a handoff. Selftest covers both sides.
- docs said --accept was executed. It is not: --accept is prose placed in the worker's
  brief, --verify is the command the engine runs at done and again at fold. Corrected
  in SKILL.md, README.md and references/, and tools/demo.py asserts the executed gate.
- watch.py + monitor.html gained FANOUT_ANON=1 (paths printed as ~) and serve the first
  paint inline, so a screenshot of the board cannot carry a username.
MSG
  git log --oneline -1
  git status --short --branch
else
  echo "already a git repo; nothing committed"
fi

cat <<EOF

== you do these two steps ==

1. Create the repository: https://github.com/new  (name: $REPO, public, no README)
   or, with the gh CLI:  gh repo create $REPO --public --source . --push

2. Push:
   git remote add origin https://github.com/$HANDLE/$REPO.git
   git push -u origin main

Then, from any machine:
   npx skills add $HANDLE/$REPO
   claude plugin marketplace add $HANDLE/$REPO && claude plugin install $REPO@$REPO
EOF
