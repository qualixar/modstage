#!/usr/bin/env bash
set -euo pipefail

REF="${1:-main}"
DEST="${2:-$HOME/.gemini/config/plugins/modstage}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "ModStage requires Python 3.10 or newer (python3 not found)." >&2
  exit 1
fi

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
  echo "ModStage requires Python 3.10 or newer (found $(python3 --version 2>&1))." >&2
  exit 1
}

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required to download ModStage." >&2
  exit 1
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [[ "$REF" =~ ^v[0-9] ]]; then
  ARCHIVE_URL="https://github.com/qualixar/modstage/archive/refs/tags/${REF}.tar.gz"
else
  ARCHIVE_URL="https://github.com/qualixar/modstage/archive/refs/heads/${REF}.tar.gz"
fi

echo "Downloading Qualixar ModStage (${REF})..."
curl -fsSL "$ARCHIVE_URL" -o "$TMP_DIR/modstage.tar.gz"
tar -xzf "$TMP_DIR/modstage.tar.gz" -C "$TMP_DIR"

SRC_DIR="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
if [ -z "$SRC_DIR" ] || [ ! -x "$SRC_DIR/antigravity/bin/install-antigravity-plugin" ]; then
  echo "Downloaded archive is missing antigravity/bin/install-antigravity-plugin." >&2
  exit 1
fi

"$SRC_DIR/antigravity/bin/install-antigravity-plugin" "$DEST"
echo "Done. Restart Google Antigravity and open ModStage from the sidebar (or ask Antigravity to call open_modstage)."
