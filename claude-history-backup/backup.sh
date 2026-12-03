#!/bin/bash
# Copy Claude Code's local history from the Mac to the NAS (incremental, never deletes on the NAS).
#
# What: ~/.claude/projects (chats + memory for every project), skills, history.jsonl, settings.json,
# settings.local.json. Not included: plugins, caches, file-history (re-creatable or low value).
# Where: /volume1/docker/claude-history on the NAS (mode 700). These chats contain pasted secrets, so the copy stays
# out of the Obsidian vault, out of git and out of any index.
# How: tar over ssh (Apple's rsync cannot authenticate to the NAS). Only files newer than the last successful run
# are sent; sizes are checked on the NAS afterwards; the marker only moves on success.
# Restore: copy the folders back into ~/.claude (the NAS copy keeps the same layout).
SRC=${CLAUDE_HOME:-$HOME/.claude}
STATE=${STATE_DIR:-$HOME/.claude-history-backup}
DEST=${NAS_DEST:-/volume1/docker/claude-history}
LOG="$STATE/backup.log"
mkdir -p "$STATE"
set -o pipefail
log() { echo "$(date '+%F %T') $*" >> "$LOG"; echo "$*"; }

# one run at a time (the schedule can fire while a long copy is still going); a lock older than 3 hours is stale
if [ -d "$STATE/lock" ] && [ -n "$(find "$STATE/lock" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then rmdir "$STATE/lock" 2>/dev/null; fi
mkdir "$STATE/lock" 2>/dev/null || { log "another run is in progress; skipping"; exit 0; }
trap 'rmdir "$STATE/lock" 2>/dev/null' EXIT

SSH=""
if [ -n "${SSH_CMD:-}" ]; then
  SSH="$SSH_CMD"
else
  for h in "ssh -o BatchMode=yes -o ConnectTimeout=15 schoerro-agent" \
           "ssh -o BatchMode=yes -o ConnectTimeout=15 schoerro-lan"; do
    if $h true 2>/dev/null; then SSH="$h"; break; fi
  done
fi
[ -n "$SSH" ] || { log "FAILED: NAS not reachable (is Tailscale on, or the Mac on the home network?)"; exit 1; }

START=$(mktemp "$STATE/start.XXXXXX")
cd "$SRC" || { log "FAILED: $SRC missing"; exit 1; }
LIST="$STATE/list.nul"; SIZES="$STATE/sizes.tsv"; : > "$LIST"
if [ -f "$STATE/marker" ]; then
  find projects skills -type f -newer "$STATE/marker" -print0 >> "$LIST" 2>/dev/null
  for f in history.jsonl settings.json settings.local.json; do [ "$f" -nt "$STATE/marker" ] && printf '%s\0' "$f" >> "$LIST"; done
else
  find projects skills -type f -print0 >> "$LIST" 2>/dev/null
  for f in history.jsonl settings.json settings.local.json; do [ -f "$f" ] && printf '%s\0' "$f" >> "$LIST"; done
fi
N=$(tr -cd '\0' < "$LIST" | wc -c | tr -d ' ')
if [ "$N" -eq 0 ]; then log "nothing new"; mv -f "$START" "$STATE/marker"; exit 0; fi

: > "$SIZES"
while IFS= read -r -d '' f; do printf '%s\t%s\n' "$(wc -c < "$f" | tr -d ' ')" "$f" >> "$SIZES"; done < "$LIST"

$SSH "umask 077; mkdir -p '$DEST' && chmod 700 '$DEST'" || { log "FAILED: cannot create $DEST"; rm -f "$START"; exit 1; }

# Chat files (.jsonl) are append-only and can be hundreds of MB: when the NAS already holds a copy that is a true
# prefix of the local file (size smaller or equal AND the last 4 KB of that prefix match), send only the new tail.
# Everything else is sent whole.
DELTA="$STATE/delta.txt"; FULL="$STATE/full.nul"; DELTASZ="$STATE/delta-sizes.tsv"; : > "$DELTA"; : > "$FULL"; : > "$DELTASZ"
REMOTE_INFO=$(tr '\0' '\n' < "$LIST" | grep '\.jsonl$' \
  | $SSH "cd '$DEST' 2>/dev/null && while IFS= read -r f; do if [ -f \"\$f\" ]; then s=\$(wc -c < \"\$f\" | tr -d ' '); c=\$(tail -c 4096 \"\$f\" | cksum | cut -d' ' -f1); printf '%s\t%s\t%s\n' \"\$s\" \"\$c\" \"\$f\"; fi; done")
while IFS=$'\t' read -r rs rc f; do
  [ -n "$f" ] && [ -f "$f" ] || continue
  ls_=$(wc -c < "$f" | tr -d ' ')
  if [ "$rs" -gt 0 ] && [ "$rs" -le "$ls_" ] && [ "$(head -c "$rs" "$f" | tail -c 4096 | cksum | cut -d' ' -f1)" = "$rc" ]; then
    printf '%s\n' "$f" >> "$DELTA"; printf '%s\t%s\n' "$rs" "$f" >> "$DELTASZ"
  fi
done <<< "$REMOTE_INFO"
while IFS= read -r -d '' f; do grep -qxF -- "$f" "$DELTA" || printf '%s\0' "$f" >> "$FULL"; done < "$LIST"

if [ -s "$FULL" ]; then
  COPYFILE_DISABLE=1 tar czf - --null -T "$FULL" 2>"$STATE/tar.err" \
    | $SSH "umask 077; cd '$DEST' && tar xzf - --no-same-owner" \
    || { log "FAILED: transfer ($(tr '\n' ' ' < "$STATE/tar.err" | cut -c1-200))"; rm -f "$START"; exit 1; }
fi
while IFS=$'\t' read -r rs f; do
  tail -c +$((rs + 1)) "$f" | $SSH "umask 077; cd '$DEST' && cat >> \"$f\"" \
    || { log "FAILED: appending to $f"; rm -f "$START"; exit 1; }
done < "$DELTASZ"
ND=$(wc -l < "$DELTA" | tr -d ' ')

# verify: every file is present on the NAS and at least as large as when the run started (live chats only grow)
BAD=$($SSH "cd '$DEST' && while IFS=\$'\t' read -r s f; do t=\$(wc -c < \"\$f\" 2>/dev/null | tr -d \" \"); [ -n \"\$t\" ] || t=-1; [ \"\$t\" -ge \"\$s\" ] || echo \"\$f\"; done" < "$SIZES")
if [ -n "$BAD" ]; then log "FAILED: verification, missing or short on the NAS: $(echo "$BAD" | head -3 | tr '\n' ';')"; rm -f "$START"; exit 1; fi
MB=$(awk -F'\t' '{s+=$1} END{printf "%.1f", s/1048576}' "$SIZES")
mv -f "$START" "$STATE/marker"
log "ok: $N files ($ND as appended tails), $MB MB of files covered and verified"
exit 0
