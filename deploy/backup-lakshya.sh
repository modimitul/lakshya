#!/usr/bin/env bash
# Lakshya backup: copies the database and its encryption key into one dated archive.
#
#   bash ~/lakshya/deploy/backup-lakshya.sh            # make a backup now
#
# Both files are needed to restore: lakshya.db holds the data (encrypted) and
# .secret.key is the only key that can read it. Keep the archive somewhere private.
# Backups go to ~/lakshya-backups; the newest 30 are kept.
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/lakshya}"
DATA_DIR="${LAKSHYA_DATA_DIR:-$APP_DIR/data}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/lakshya-backups}"
KEEP="${KEEP:-30}"

[ -f "$DATA_DIR/lakshya.db" ] || { echo "No database at $DATA_DIR/lakshya.db" >&2; exit 1; }
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

STAMP="$(date +%Y-%m-%d_%H%M)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# A consistent copy even while the app is running (SQLite online backup).
python3 - "$DATA_DIR/lakshya.db" "$WORK/lakshya.db" << 'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
src.close(); dst.close()
PY
if [ -f "$DATA_DIR/.secret.key" ]; then
  cp -p "$DATA_DIR/.secret.key" "$WORK/.secret.key"
else
  echo "Note: no .secret.key file (the key may come from the LAKSHYA_SECRET_KEY setting) — keep that value safe too."
fi

ARCHIVE="$BACKUP_DIR/lakshya-backup-$STAMP.tgz"
tar czf "$ARCHIVE" -C "$WORK" .
chmod 600 "$ARCHIVE"

# keep only the newest $KEEP backups
ls -1t "$BACKUP_DIR"/lakshya-backup-*.tgz 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f

echo "Backup saved: $ARCHIVE ($(du -h "$ARCHIVE" | cut -f1))"
