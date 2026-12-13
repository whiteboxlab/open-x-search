#!/usr/bin/env bash
set -euo pipefail

SKILL_NAME="open-x-search"
REPO_URL="https://github.com/whiteboxlab/open-x-search.git"

# Pick Python 3.10+
pick_python() {
  for bin in python3 python; do
    if command -v "$bin" >/dev/null 2>&1; then
      if "$bin" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        echo "$bin"
        return 0
      fi
    fi
  done
  return 1
}

PY_BIN="$(pick_python || true)"
if [ -z "$PY_BIN" ]; then
  echo "error: Python 3.10+ is required. Please install Python 3.10 or newer first." >&2
  exit 1
fi

# Determine source directory: local repo checkout or fresh shallow clone
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

TMP_CLONE=""
cleanup() {
  if [ -n "$TMP_CLONE" ] && [ -d "$TMP_CLONE" ]; then
    rm -rf "$TMP_CLONE"
  fi
}
trap cleanup EXIT

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/SKILL.md" ] && [ -f "$SCRIPT_DIR/scripts/xsearch.py" ]; then
  SRC_DIR="$SCRIPT_DIR"
else
  TMP_CLONE="$(mktemp -d)"
  echo "Cloning $REPO_URL ..."
  git clone --depth 1 "$REPO_URL" "$TMP_CLONE/repo" >/dev/null
  SRC_DIR="$TMP_CLONE/repo"
fi

# Detect installed agent skill roots (override with OPEN_X_SEARCH_SKILL_DIR)
TARGETS=()
if [ -n "${OPEN_X_SEARCH_SKILL_DIR:-}" ]; then
  TARGETS+=("$OPEN_X_SEARCH_SKILL_DIR")
else
  for root in "$HOME/.agents/skills" "$HOME/.claude/skills" "$HOME/.cursor/skills"; do
    if [ -d "$root" ]; then
      TARGETS+=("$root/$SKILL_NAME")
    fi
  done
  if [ "${#TARGETS[@]}" -eq 0 ]; then
    TARGETS+=("$HOME/.agents/skills/$SKILL_NAME")
  fi
fi

for dst in "${TARGETS[@]}"; do
  rm -rf "$dst"
  mkdir -p "$dst/references" "$dst/scripts"
  cp "$SRC_DIR/SKILL.md" "$dst/SKILL.md"
  cp -R "$SRC_DIR/references/." "$dst/references/"
  cp -R "$SRC_DIR/scripts/." "$dst/scripts/"
  find "$dst" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
  echo "Installed skill to: $dst"
done

FIRST_TARGET="${TARGETS[0]}"
echo ""
echo "Running doctor check..."
"$PY_BIN" "$FIRST_TARGET/scripts/xsearch.py" doctor
