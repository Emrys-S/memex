#!/bin/bash
# vault-perms-fix.sh (added 2026-11-30; DSM task 20, every 5 minutes, as root)
# NAS pipelines write into the vault as root, but Syncthing runs as claude-agent: it could not apply Mac edits or
# deletions in root-owned folders, and an unreadable folder also broke its file watcher. Hand every vault entry back to
# claude-agent and make sure folders can be entered and files read. Touches only the vault; adds permissions, never removes.
V=${VAULT:-/volume1/docker/obsidian-vault/vault}
[ -e "$V/.stfolder" ] || exit 0      # not the vault (or not mounted): do nothing
n=$(find "$V" -xdev ! -user claude-agent -print -exec chown -h claude-agent:users {} + | wc -l)
m=$(find "$V" -xdev \( -type d ! -perm -755 -o -type f ! -perm -644 \) -print -exec chmod u+rwX,go+rX {} + | wc -l)
[ $((n + m)) -gt 0 ] && echo "$(date '+%F %T') owner fixed: $n, permissions fixed: $m" >> /var/log/vault-perms-fix.log
exit 0
