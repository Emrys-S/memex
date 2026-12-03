#!/bin/bash
# Daily: mirror the NAS's restic repo (Google Drive) onto the Pi's drive.
# The Pi holds ciphertext only -- it has no restic password.
# Deletions upstream (restic prune) are kept 30 days in restic-repo-deleted/.
set -uo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin

REMOTE="gdrive-backup:restic-repo"
DEST=/mnt/pidrive/restic-repo
DELDIR=/mnt/pidrive/restic-repo-deleted
LOGDIR=/home/emrys/logs
STATE=/home/emrys/status
STALE_HOURS=36
mkdir -p "$LOGDIR" "$STATE"
LOG="$LOGDIR/mirror-$(date +%F).log"

fail() { echo "FAIL: $*" | tee -a "$LOG"; pi-notify "✗ Pi backup mirror: $*" || true; exit 1; }

mountpoint -q /mnt/pidrive || fail "/mnt/pidrive is not mounted (drive missing?)"
mkdir -p "$DEST" "$DELDIR"

echo "=== mirror started $(date -Is) ===" >> "$LOG"
rclone sync "$REMOTE" "$DEST" \
    --backup-dir "$DELDIR/$(date +%F-%H%M)" \
    --max-delete 300 --transfers 4 --fast-list --retries 3 \
    --log-file "$LOG" -v \
    || fail "rclone sync failed (see $LOG)"

# Cheap integrity check every run (names + sizes); full checksum compare on Sundays.
if [ "$(date +%u)" = 7 ]; then CHECK_ARGS=(); else CHECK_ARGS=(--size-only); fi
rclone check "$REMOTE" "$DEST" "${CHECK_ARGS[@]}" --one-way --log-file "$LOG" \
    || fail "rclone check found differences (see $LOG)"

# Is the NAS actually still producing snapshots? Newest snapshot file in the mirror.
newest=$(find "$DEST/snapshots" -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
[ -n "$newest" ] || fail "no snapshots found in the mirror"
age_h=$(( ( $(date +%s) - ${newest%.*} ) / 3600 ))
if [ "$age_h" -gt "$STALE_HOURS" ]; then
    pi-notify "⚠ NAS backup is stale: newest restic snapshot is ${age_h}h old (limit ${STALE_HOURS}h). The Pi mirror itself is fine." || true
fi

find "$DELDIR" -mindepth 1 -maxdepth 1 -mtime +30 -exec rm -rf {} + 2>/dev/null
find "$LOGDIR" -name 'mirror-*.log' -mtime +30 -delete

size=$(du -sh "$DEST" | cut -f1)
echo "$(date -Is) ok size=$size newest_snapshot_age_h=$age_h" > "$STATE/mirror.ok"
echo "=== mirror finished $(date -Is) size=$size snapshot_age=${age_h}h ===" >> "$LOG"
