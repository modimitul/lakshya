#!/usr/bin/env bash
# Restore Lakshya from a backup file made on the Backup & restore page (or with: python -m core.backup make).
#
#   bash ~/lakshya/deploy/restore-lakshya.sh ~/lakshya-backup-2027-01-01_1800.lakshya-backup
#   bash ~/lakshya/deploy/restore-lakshya.sh --check ~/lakshya-backup-...   # dry run: only shows what's inside
#
# Asks for the backup's passphrase, checks every part of the file, asks you to type RESTORE, keeps a copy of
# the current data in ~/lakshya/data/backups/, then replaces the data. The app is stopped during the restore
# and started again afterwards.
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/lakshya}"
SERVICE="${SERVICE:-lakshya}"
MODE="restore"
if [ "${1:-}" = "--check" ]; then MODE="check"; shift; fi
FILE="${1:-}"
[ -n "$FILE" ] || { echo "Usage: bash $0 [--check] <backup file>" >&2; exit 1; }
[ -f "$FILE" ] || { echo "Backup file not found: $FILE" >&2; exit 1; }
FILE="$(readlink -f "$FILE")"
PY="$APP_DIR/.venv/bin/python"
[ -x "$PY" ] || PY="python3"
export LAKSHYA_DATA_DIR="${LAKSHYA_DATA_DIR:-$APP_DIR/data}"
cd "$APP_DIR"

if [ "$MODE" = "check" ]; then
  exec "$PY" -m core.backup check "$FILE"
fi

STOPPED=0
if systemctl is-active --quiet "$SERVICE" 2>/dev/null; then
  echo "Stopping $SERVICE for the restore…"
  sudo systemctl stop "$SERVICE"
  STOPPED=1
fi
restart() { if [ "$STOPPED" = 1 ]; then echo "Starting $SERVICE again…"; sudo systemctl start "$SERVICE"; fi; }
trap restart EXIT

"$PY" -m core.backup restore "$FILE"
