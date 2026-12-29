#!/usr/bin/env bash
# host_probe.sh — run the host adapter's legs on YOUR machine and print a paste-ready report.
#
#   bash tools/host_probe.sh                 # mock host: the whole loop, no vendor binary, no cost
#   bash tools/host_probe.sh claude          # detect + verify + build --dry: reads your binary, launches nothing
#   bash tools/host_probe.sh claude --live   # also launch/reap/chase(dry)/stop one real child (your login, your quota)
#   bash tools/host_probe.sh all             # every host `detect` reports ready=yes
#
# Why this exists: `scripts/hosts.py` builds each child's argv from a flag table that is
# runtime-probed with `<bin> --help`, so a `claude` or `cursor-agent` installed on your box knows
# things the author's box never saw. This runs the adapter's own commands against it and prints the
# lines it emitted, verbatim — that is the evidence the per-host docs are missing. Nothing is
# uploaded: paste the block into the issue form named at the end.
#
# The last line is the verdict: `pass` every leg came back ok · `findings` at least one leg failed and
# the per-leg `PROBE leg=... verdict=...` lines above say which · `blocked` the probe could not run at
# all (no interpreter, or no ready host). CI greps `^PROBE verdict=pass`, so a human and a pipeline
# read the same line.
#
# Paths print as `~` (`FANOUT_ANON=1`) so a report cannot leak a home directory, and the probe prints
# its own commands relative to the repo for the same reason. `--live` starts one child per host and
# stops it; `chase` stays `--dry`, so no follow-up prompt is ever sent. The `qoder` host is an MCP
# route with no process to spawn, so its launch leg is always `--dry`.
set -u
set -o pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FAN="scripts/fan.py"
HOSTS="scripts/hosts.py"
export FANOUT_ANON=1

HOST="mock"
LIVE=0
KEEP=0
for a in "$@"; do
  case "$a" in
    --live) LIVE=1 ;;
    --keep) KEEP=1 ;;
    -h | --help) sed -n '2,20p' "$0"; exit 0 ;;
    mock | qoder | qodercli | claude | cursor | grok | all) HOST="$a" ;;
    *) echo "usage: bash tools/host_probe.sh [host|all] [--live] [--keep]" >&2; exit 1 ;;
  esac
done

if [ -n "${PYTHON:-}" ]; then PY="$PYTHON"
elif command -v python >/dev/null 2>&1; then PY=python
elif command -v python3 >/dev/null 2>&1; then PY=python3
else
  echo "PROBE verdict=blocked note=no-python-interpreter (set PYTHON=/path/to/python)"
  exit 1
fi

PROJ="$(mktemp -d 2>/dev/null)" || PROJ="${TMPDIR:-/tmp}/fanout-probe.$$"
mkdir -p "$PROJ"
trap '[ "$KEEP" = 1 ] || rm -rf "$PROJ"' EXIT

# A report is meant to be pasted into a public issue, so no leg may print a home directory.
# `FANOUT_ANON=1` covers what the engine prints; this covers the raw binary paths `detect` reports.
scrub() {
  "$PY" -I -c '
import os, sys
h = os.path.expanduser("~")
alts = {h, h.replace("\\", "/")}
if h[1:2] == ":":                       # the msys form of a Windows home: C:\\x -> /c/x
    alts.add("/" + h[0].lower() + h[1:].replace("\\", "/").replace(":", ""))
for line in sys.stdin:
    for a in sorted(alts, key=len, reverse=True):
        line = line.replace(a, "~")
    sys.stdout.write(line)
'
}

LEG_NAMES=()
LEG_VERDICTS=()
RC_ALL=0

# leg <name> <accepted-codes> <args...> — run one command, keep its output, grade its exit code.
leg() {
  name="$1" expect="$2"
  shift 2
  shown="$*"; shown="${shown//$ROOT\//}"; shown="${shown//$PROJ/RUN}"
  out="$("$@" 2>&1 | scrub)"; rc=$?
  printf '\n[%s] $ %s\n' "$name" "$shown"
  printf '%s\n' "$out" | sed 's/^/  /'
  v="error-rc$rc"
  case "$rc" in
    0) v=ok ;;
    1) case ",$expect," in *,1,) v=findings ;; esac ;;
    2) case ",$expect," in *,2,) v=absent ;; esac ;;
    3) case ",$expect," in *,3,) v=no-run ;; esac ;;
  esac
  case "$v" in error-*) RC_ALL=1 ;; esac
  LEG_NAMES+=("$name")
  LEG_VERDICTS+=("$v")
  printf '  => LEG %s rc=%d verdict=%s\n' "$name" "$rc" "$v"
}

echo "=== FANOUT HOST PROBE ==================================================="
SHA="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo not-a-git-checkout)"
echo "date=$(date -u +%Y-%m-%dT%H:%M:%SZ) repo_sha=$SHA interpreter=$("$PY" -V 2>&1)"

leg detect 0 "$PY" -I "$ROOT/$HOSTS" detect

if [ "$HOST" = all ]; then
  TARGETS="$("$PY" -I "$ROOT/$HOSTS" detect 2>/dev/null \
        | awk '/^HOST / && /ready=yes/ {print $2}' | tr '\n' ' ' | sed 's/ *$//')"
else
  TARGETS="$HOST"
fi
if [ -z "${TARGETS// /}" ]; then
  echo "PROBE verdict=blocked note=no-ready-hosts (mock is always ready; try a named host)"
  exit 0
fi

# `verify` caches its verdict inside the run dir, so the run exists before any host leg runs.
"$PY" -I "$ROOT/$FAN" init --name probe --kind code --max-parallel 2 --root "$PROJ" >/dev/null 2>&1
printf 'PONG\n' >"$PROJ/probe.txt"
"$PY" -I "$ROOT/$FAN" task --id T01 --title "probe unit" --kind code --owns probe.txt \
  --accept "probe.txt exists" --verify "ls probe.txt" --root "$PROJ" >/dev/null 2>&1
"$PY" -I "$ROOT/$FAN" plan --root "$PROJ" >/dev/null 2>&1
"$PY" -I "$ROOT/$FAN" dispatch --task T01 --out "$PROJ/.fanout/prompts/T01.txt" --root "$PROJ" >/dev/null 2>&1
echo
echo "run=probe task=T01 owns=probe.txt verify='ls probe.txt' (the engine's gate, not the probe's)"

for h in $TARGETS; do
  echo
  echo "--- host=$h ------------------------------------------------------------"
  leg verify 012 "$PY" -I "$ROOT/$HOSTS" verify --host "$h" --root "$PROJ"
  leg build 012 "$PY" -I "$ROOT/$HOSTS" build --task T01 --host "$h" --dry --root "$PROJ"
  if [ "$h" = qoder ]; then
    leg launch 012 "$PY" -I "$ROOT/$HOSTS" launch --task T01 --host qoder --dry --root "$PROJ"
    echo "  (qoder is kind=mcp: the agent calls create_chat_session, so nothing to reap or stop here)"
  elif [ "$LIVE" = 1 ] || [ "$h" = mock ]; then
    leg launch 012 "$PY" -I "$ROOT/$HOSTS" launch --task T01 --host "$h" --root "$PROJ"
    leg reap 01 "$PY" -I "$ROOT/$HOSTS" reap --task T01 --root "$PROJ"
    leg chase 012 "$PY" -I "$ROOT/$HOSTS" chase --task T01 --host "$h" --dry \
      --text "probe follow-up: report the file you wrote" --root "$PROJ"
    leg stop 012 "$PY" -I "$ROOT/$HOSTS" stop --task T01 --root "$PROJ"
  else
    echo "  (launch/reap/chase/stop skipped: pass --live to run them against a real child)"
  fi
done

echo
echo "=== SUMMARY =============================================================="
i=0
while [ "$i" -lt "${#LEG_NAMES[@]}" ]; do
  printf 'PROBE leg=%s verdict=%s\n' "${LEG_NAMES[$i]}" "${LEG_VERDICTS[$i]}"
  i=$((i + 1))
done
if [ "$RC_ALL" = 0 ]; then V=pass
else V=findings
fi
printf 'PROBE verdict=%s hosts=%s live=%s anon=%s\n' "$V" "$(echo "$TARGETS" | tr ' ' ',')" "$LIVE" "$FANOUT_ANON"
echo "REPORT  paste everything above into the issue form:"
echo "        https://github.com/suyogt9411/fanout-build/issues/new?template=host-report.yml"
[ "$KEEP" = 1 ] && echo "KEPT    run dir: $PROJ"
exit "$RC_ALL"
