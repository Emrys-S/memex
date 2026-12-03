#!/bin/bash
# Local test: the "NAS" is a folder on this Mac, reached through a fake ssh command.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
FAIL=0; ok(){ echo "  ok   $1"; }; bad(){ echo "  FAIL $1"; FAIL=1; }
check(){ if eval "$2"; then ok "$1"; else bad "$1"; fi; }
mkdir -p "$T/claude/projects/-p1/memory" "$T/claude/skills/s" "$T/nas"
echo "chat one" > "$T/claude/projects/-p1/aaa.jsonl"; echo mem > "$T/claude/projects/-p1/memory/m.md"
echo "skill" > "$T/claude/skills/s/SKILL.md"; echo "h" > "$T/claude/history.jsonl"; echo "{}" > "$T/claude/settings.json"
echo "plugin junk" > "$T/claude/plugins.txt"; mkdir -p "$T/claude/plugins"; echo junk > "$T/claude/plugins/x.js"
printf '#!/bin/bash\nexec bash -c "$*"\n' > "$T/fakessh"; chmod +x "$T/fakessh"
run(){ CLAUDE_HOME="$T/claude" STATE_DIR="$T/state" NAS_DEST="$T/nas/dest" SSH_CMD="$T/fakessh" bash "$HERE/backup.sh"; }
echo "1. first run sends everything wanted"
run > "$T/o1" 2>&1; check "exit 0" "[ $? -eq 0 ]"
check "chat copied" "grep -q 'chat one' '$T/nas/dest/projects/-p1/aaa.jsonl'"
check "memory copied" "[ -f '$T/nas/dest/projects/-p1/memory/m.md' ]"
check "skill + history + settings copied" "[ -f '$T/nas/dest/skills/s/SKILL.md' ] && [ -f '$T/nas/dest/history.jsonl' ] && [ -f '$T/nas/dest/settings.json' ]"
check "plugins not copied" "[ ! -e '$T/nas/dest/plugins' ]"
check "dest is mode 700" "[ \"\$(stat -f %Lp '$T/nas/dest')\" = 700 ]"
echo "2. nothing changed -> nothing sent"
sleep 1; run > "$T/o2" 2>&1; check "says nothing new" "grep -q 'nothing new' '$T/o2'"
echo "3. only changed files are sent; deletions are not mirrored"
sleep 1; echo "more" >> "$T/claude/projects/-p1/aaa.jsonl"; echo new > "$T/claude/projects/-p1/bbb.jsonl"; rm "$T/claude/projects/-p1/memory/m.md"
run > "$T/o3" 2>&1; check "2 files sent" "grep -q 'ok: 2 files' '$T/o3'"
check "appended chat updated" "grep -q more '$T/nas/dest/projects/-p1/aaa.jsonl'"
check "deleted local file kept on NAS" "[ -f '$T/nas/dest/projects/-p1/memory/m.md' ]"
echo "4. failures do not move the marker"
sleep 1; echo x >> "$T/claude/history.jsonl"
printf '#!/bin/bash\nexit 255\n' > "$T/badssh"; chmod +x "$T/badssh"
CLAUDE_HOME="$T/claude" STATE_DIR="$T/state" NAS_DEST="$T/nas/dest" SSH_CMD="$T/badssh" bash "$HERE/backup.sh" > "$T/o4" 2>&1
check "reports failure" "[ \$? -ne 0 ] || grep -q FAILED '$T/o4'"
run > "$T/o5" 2>&1; check "next good run still sends the missed change" "grep -q 'ok: 1 files' '$T/o5' && grep -q '^x' '$T/nas/dest/history.jsonl'"
echo "4b. growing chat file is sent as a tail, and a rewritten one in full"
sleep 1; head -c 200000 /dev/urandom | base64 > "$T/claude/projects/-p1/big.jsonl"; run > /dev/null 2>&1
sleep 1; echo "tail line" >> "$T/claude/projects/-p1/big.jsonl"; run > "$T/o8" 2>&1
check "append sent as a tail" "grep -q '(1 as appended tails)' '$T/o8'"
check "NAS copy identical to local" "cmp -s '$T/claude/projects/-p1/big.jsonl' '$T/nas/dest/projects/-p1/big.jsonl'"
sleep 1; echo "REWRITTEN" > "$T/claude/projects/-p1/big.jsonl"; run > "$T/o9" 2>&1
check "rewritten file sent in full, not appended" "cmp -s '$T/claude/projects/-p1/big.jsonl' '$T/nas/dest/projects/-p1/big.jsonl'"
sleep 1; head -c 90000 /dev/urandom | base64 > "$T/claude/projects/-p1/big.jsonl"; run > "$T/o10" 2>&1
check "different content of larger size is not appended onto a stale copy" "cmp -s '$T/claude/projects/-p1/big.jsonl' '$T/nas/dest/projects/-p1/big.jsonl'"
echo "5. overlapping run is skipped, stale lock is cleared"
mkdir "$T/state/lock"; run > "$T/o6" 2>&1; check "skips while locked" "grep -q 'in progress' '$T/o6'"
touch -t 202001010000 "$T/state/lock"; sleep 1; echo y >> "$T/claude/history.jsonl"; run > "$T/o7" 2>&1
check "stale lock cleared and run proceeds" "grep -q 'ok:' '$T/o7'"
check "lock released afterwards" "[ ! -d '$T/state/lock' ]"
[ $FAIL -eq 0 ] && echo "ALL PASSED" || { echo "SOME FAILED"; exit 1; }
