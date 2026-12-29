#!/usr/bin/env bash
# install.sh — put the fanout-build skill into a host's skills folder.
#
#   bash tools/install.sh                     # auto: every host folder that exists here
#   bash tools/install.sh --target claude     # one host, folder created when missing
#   bash tools/install.sh --target all        # all three hosts
#   bash tools/install.sh --target all --dry  # print the plan, write nothing
#
# Copies exactly the pieces a skill folder needs: SKILL.md, references/, scripts/. It never
# copies plugin/, tools/, a manifest or the repo root, because a `.claude-plugin` inside
# ~/.qoder/skills/ makes Qoder register that folder twice under two ids.
# No sudo, no network, no package installs. It does not edit a host config file: it prints the
# scoped permission snippet and the path it would go at, and the user pastes it themselves.
set -euo pipefail

NAME="fanout-build"
PIECES="SKILL.md references scripts"
# names that must never end up inside a skills folder
JUNK="plugin tools .claude-plugin .codex-plugin README.md AGENTS.md LICENSE .gitignore .github"
COPIED=0

usage() { sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; }
die() { echo "FAIL reason=$1${2:+ value=$2}" >&2; exit "${3:-1}"; }

# --- home, resolved per shell. Git Bash exports USERPROFILE in Windows form. -------------
if [ -n "${USERPROFILE:-}" ] && command -v cygpath >/dev/null 2>&1; then
  HOME_DIR="$(cygpath -u "$USERPROFILE")"
else
  HOME_DIR="${HOME:-${USERPROFILE:-}}"
fi
[ -n "$HOME_DIR" ] || die no-home-directory "set HOME or USERPROFILE" 2

# --- repo root, from the script's own location, so any cwd works --------------------------
TOOLS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
FROM="$(dirname "$TOOLS_DIR")"
TARGET="auto"
DRY=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --target) [ "$#" -ge 2 ] || die missing-value "flag=--target" 2
              TARGET="$2"; shift 2 ;;
    --from)   [ "$#" -ge 2 ] || die missing-value "flag=--from" 2
              if ! FROM="$(cd "$2" 2>/dev/null && pwd)"; then die no-such-dir "flag=--from path=$2" 2; fi
              shift 2 ;;
    --dry)    DRY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die unknown-argument "$1" 2 ;;
  esac
done

[ -f "$FROM/SKILL.md" ] || die not-a-skill-tree "$FROM"
for p in $PIECES; do
  [ -e "$FROM/$p" ] || die missing-piece "$p"
done

# --- host -> skills folder, the folders cited in references/host-facts.md -----------------
host_exists() {
  case "$1" in
    qoder)  if [ -d "$HOME_DIR/.qoder" ]; then return 0; fi ;;
    claude) if [ -d "$HOME_DIR/.claude" ]; then return 0; fi ;;
    cursor) if [ -d "$HOME_DIR/.cursor" ] || [ -d "$HOME_DIR/.agents" ] || [ -d "$HOME_DIR/.grok" ]; then return 0; fi ;;
  esac
  return 1
}

target_dir() {
  case "$1" in
    qoder)  printf '%s\n' "$HOME_DIR/.qoder/skills/$NAME" ;;
    claude) printf '%s\n' "$HOME_DIR/.claude/skills/$NAME" ;;
    cursor)
      for root in "$HOME_DIR/.cursor" "$HOME_DIR/.agents" "$HOME_DIR/.grok"; do
        if [ -d "$root" ]; then printf '%s\n' "$root/skills/$NAME"; return; fi
      done
      printf '%s\n' "$HOME_DIR/.cursor/skills/$NAME"
      ;;
    *) return 1 ;;
  esac
}

count_files() {  # $1 = path, prints how many files it holds (1 for a plain file)
  if [ -d "$1" ]; then find "$1" -type f | wc -l | tr -d ' '; else printf '1\n'; fi
}

# --- what to paste for unattended children, printed and never written ---------------------
permissions_note() {
  case "$1" in
    qoder)
      echo "PERM host=qoder file=$HOME_DIR/.qoder/settings.local.json (this installer never writes it)"
      echo "PERM   Qoder Desktop starts children through the built-in chat tools, which run under"
      echo "PERM   the session's own permission mode, so there is nothing to paste. The Qoder CLI"
      echo "PERM   form hosts.py uses is:"
      echo "PERM   qoder -p --permission-mode accept_edits --allowed-tools Read,Edit,Write,Glob,Grep,Bash"
      ;;
    claude)
      echo "PERM host=claude file=$HOME_DIR/.claude/settings.json (this installer never writes it)"
      echo "PERM   hosts.py passes the scoped form on the child's command line:"
      echo "PERM   claude -p --permission-mode acceptEdits --permission-prompts none \\"
      echo "PERM     --allowedTools Read,Edit,Write,MultiEdit,Glob,Grep,Bash"
      echo "PERM   Paste into the file only if you launch children by hand; the settings.json"
      echo "PERM   permissions grammar is not cited in references/host-facts.md - unverified."
      ;;
    cursor)
      echo "PERM host=cursor file=$HOME_DIR/.grok/config.toml (this installer never writes it)"
      echo "PERM   hosts.py passes the scoped form on the child's command line:"
      echo "PERM   grok -p --always-approve --allow Edit --allow Bash --output-format json"
      echo "PERM   The vendor-cited config dialect is TOML rules, deny beats allow:"
      echo "PERM     [ui]"
      echo "PERM     permission_mode = \"approve\""
      echo "PERM     [permission]"
      echo "PERM     rules = [{ action = \"allow\", tool = \"edit\", pattern = \"**\" }]"
      echo "PERM   ~/.cursor/cli-config.json and the Shell(git)/Read(src/**) grammar are third-party"
      echo "PERM   only in references/host-facts.md - unverified, and hosts.py never emits them."
      ;;
  esac
}

install_one() {
  host="$1"
  dest="$(target_dir "$host")" || die unknown-host "$host"
  case "$dest" in
    */"$NAME") ;;
    *) die target-not-a-skill-folder "$dest" ;;
  esac
  case "$dest/" in
    "$FROM"/*) die target-inside-source-tree "$dest" ;;
  esac
  # a manifest or a repo-only file must not be sitting inside a piece we are about to copy
  for p in $PIECES; do
    for j in $JUNK; do
      if [ -e "$FROM/$p/$j" ]; then
        die "$j-inside-a-copied-piece" "$FROM/$p/$j"
      fi
    done
  done
  # never overwrite a folder we did not install
  if [ -d "$dest" ] && [ ! -f "$dest/SKILL.md" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ]; then
    die target-not-owned "$dest holds no SKILL.md but is not empty"
  fi
  if [ "$DRY" -eq 1 ]; then
    echo "PLAN host=$host dir=$dest"
    for p in $PIECES; do
      echo "  DRY $p files=$(count_files "$FROM/$p")"
    done
  else
    if [ -d "$dest" ]; then echo "OVERWRITE host=$host dir=$dest"; else mkdir -p "$dest"; fi
    for p in $PIECES; do
      if [ -d "$FROM/$p" ]; then
        rm -rf "${dest:?}/$p"
        mkdir -p "$dest/$p"
        cp -R "$FROM/$p/." "$dest/$p/"
      else
        cp -f "$FROM/$p" "$dest/$p"
      fi
      echo "COPY $p -> $dest/$p files=$(count_files "$dest/$p")"
      COPIED=$((COPIED + $(count_files "$dest/$p")))
    done
    find "$dest" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
    for j in $JUNK; do
      if [ -e "$dest/$j" ]; then die "$j-reached-the-skills-folder" "$dest"; fi
    done
  fi
  permissions_note "$host"
  echo "INSTALL host=$host dir=$dest dry=$DRY"
}

case "$TARGET" in
  qoder|claude|cursor) HOSTS="$TARGET" ;;
  all)                 HOSTS="qoder claude cursor" ;;
  auto)
    HOSTS=""
    for h in qoder claude cursor; do
      if host_exists "$h"; then HOSTS="$HOSTS $h"; fi
    done
    ;;
  *) die bad-target "want-qoder-or-claude-or-cursor-or-all-or-auto got=$TARGET" 2 ;;
esac

if [ -z "${HOSTS//[ /]}" ]; then
  echo "SKIP reason=no-host-folder-here hint=pass-target-qoder-or-claude-or-cursor-or-all"
  echo "SKIP looked-for=$HOME_DIR/.qoder $HOME_DIR/.claude $HOME_DIR/.cursor-or-.agents-or-.grok"
  exit 0
fi

for h in $HOSTS; do
  install_one "$h"
done

# --- which hosts are actually live, straight from the adapter ----------------------------
if [ "$DRY" -eq 0 ]; then
  QODER_DEST="$(target_dir qoder)"
  if [ -f "$QODER_DEST/scripts/hosts.py" ]; then
    PY="$(command -v python || true)"
    if [ -z "$PY" ]; then PY="$(command -v python3 || true)"; fi
    if [ -n "$PY" ]; then
      echo "DETECT $PY -I $QODER_DEST/scripts/hosts.py detect"
      "$PY" -I "$QODER_DEST/scripts/hosts.py" detect || echo "NOTE detect-exited-nonzero"
    else
      echo "NOTE no-python-on-PATH-skip-detect"
    fi
  else
    echo "NOTE detect-skipped reason=qoder-target-not-installed"
  fi
  if [ "$COPIED" -eq 0 ]; then echo "NOTE no-files-copied"; fi
fi

if [ "$DRY" -eq 1 ]; then
  for p in $PIECES; do COPIED=$((COPIED + $(count_files "$FROM/$p"))); done
  echo "INSTALL targets=$(echo "$HOSTS" | wc -w | tr -d ' ') files=$COPIED dry=1 from=$FROM"
  echo "NOTE dry-run-wrote-nothing"
else
  echo "INSTALL targets=$(echo "$HOSTS" | wc -w | tr -d ' ') files=$COPIED dry=0 from=$FROM"
fi
exit 0
