#!/bin/bash
# nas-temp-monitor.sh -- temperature watch for the NAS (built 2026-11-19, after it moved into a cupboard).
# Run every 5 minutes by DSM Task Scheduler (task id 18, as root). Reads CPU (coretemp) and both HDDs (SMART, without
# waking a spun-down disk) and sends a Telegram alert through the existing bot when something runs hot.
#   Levels:  HDD warn 50 / crit 55 C (Seagate rates these drives to 60 C);  CPU warn 85 / crit 95 C (Tjmax 105 C).
#   Alerts fire when a sensor's level rises, repeat hourly while it stays elevated, and a recovery note is sent once it
#   drops 3 C below the warn level.  Every run appends one line to /var/log/nas-temp.log (a trend record for the cupboard).
#   USB disk (the old SSD, when attached): also watches its End-to-End, Command_Timeout and CRC counters and alerts on any
#   increase (state in $STATE.ssd), plus temperature (warn 60 / crit 70 C). Checked last, with a 20 s timeout.
#   TEST_ALERT=1 sends a one-off test message.   DRY=1 prints readings and sends nothing.
set -u
exec 9>/var/run/nas-temp-monitor.lock; flock -n 9 || exit 0   # one run at a time (a hung USB disk must not pile up runs)
STATE=${STATE_FILE:-/volume1/docker/secrets/nas-temp-state}
LOG=/var/log/nas-temp.log
CHAT=157757120
HDD_WARN=${HDD_WARN:-50}; HDD_CRIT=${HDD_CRIT:-55}; CPU_WARN=${CPU_WARN:-85}; CPU_CRIT=${CPU_CRIT:-95}
REPEAT=${REPEAT_SECS:-3600}; HYST=3
NOW=$(date +%s)
BOT=$(cat /volume1/docker/secrets/goose-telegram-bot-token.txt 2>/dev/null)

send() {   # $1 = text
  [ "${DRY:-}" = 1 ] && { echo "WOULD SEND: $1"; return; }
  [ -n "$BOT" ] || { echo "$(date '+%F %T') no bot token" >> "$LOG"; return; }
  curl -s -m 20 -X POST "https://api.telegram.org/bot${BOT}/sendMessage" -d chat_id="$CHAT" --data-urlencode text="$1" >/dev/null
}

declare -A T
cpu=0
for f in /sys/class/hwmon/hwmon*/temp*_input; do
  [ -r "$f" ] || continue
  v=$(( $(cat "$f") / 1000 )); [ "$v" -gt "$cpu" ] && cpu=$v
done
T[CPU]=$cpu
for d in sda sdb; do
  out=$(/usr/bin/smartctl -n standby -A /dev/$d 2>/dev/null)
  if echo "$out" | grep -q "^194 "; then
    T[$d]=$(echo "$out" | awk '$1==194 {print $10}')
  else
    T[$d]=-1    # asleep or unreadable; skip this round
  fi
done

touch "$STATE"
line="$(date '+%F %T') cpu=${T[CPU]} sda=${T[sda]} sdb=${T[sdb]}"
[ "${DRY:-}" = 1 ] && echo "$line" || { echo "$line" >> "$LOG"; [ "$(wc -l < "$LOG")" -gt 20000 ] && tail -n 10000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; }

level_of() {  # temp warn crit -> 0/1/2
  if [ "$1" -ge "$3" ]; then echo 2; elif [ "$1" -ge "$2" ]; then echo 1; else echo 0; fi
}
for s in CPU sda sdb; do
  t=${T[$s]}; [ "$t" -lt 0 ] && continue
  if [ "$s" = CPU ]; then w=$CPU_WARN; c=$CPU_CRIT; label="CPU"; else w=$HDD_WARN; c=$HDD_CRIT; label="Disk $s"; fi
  lvl=$(level_of "$t" "$w" "$c")
  prev=$(grep "^$s " "$STATE" | awk '{print $2}'); prev=${prev:-0}
  last=$(grep "^$s " "$STATE" | awk '{print $3}'); last=${last:-0}
  if [ "$lvl" -eq 0 ] && [ "$prev" -gt 0 ] && [ "$t" -gt $((w - HYST)) ]; then lvl=$prev; fi   # hysteresis: stay elevated until 3 C under warn
  msg=""
  if [ "$lvl" -gt 0 ]; then
    if [ "$lvl" -gt "$prev" ] || [ $((NOW - last)) -ge "$REPEAT" ]; then
      if [ "$lvl" -ge 2 ]; then msg="CRITICAL: $label is at ${t}C (limit ${c}C). Check ventilation in the cupboard now."
      else msg="Warning: $label is at ${t}C (warn level ${w}C). The NAS is running hot."; fi
    fi
  elif [ "$prev" -gt 0 ]; then
    msg="Recovered: $label is back to ${t}C."
  fi
  if [ -n "$msg" ]; then
    others="CPU ${T[CPU]}C, sda ${T[sda]}C, sdb ${T[sdb]}C"
    send "NAS temperature: $msg ($others)"
    last=$NOW
  fi
  grep -v "^$s " "$STATE" > "$STATE.tmp"; echo "$s $lvl $last" >> "$STATE.tmp"; mv "$STATE.tmp" "$STATE"
done

# ---- USB disk (SSD) counters and temperature ----
SS="$STATE.ssd"; touch "$SS"; found=0
[ "${FORGET_USB:-}" = 1 ] && rm -f "$STATE.usb"
for blk in ${BLKGLOB:-/sys/block/sd*}; do
  [ -e "$blk" ] || continue
  readlink -f "$blk" | grep -q usb || continue
  found=1
  dev=/dev/$(basename "$blk")
  out=$(timeout 20 /usr/bin/smartctl -d sat -A "$dev" 2>/dev/null)
  if ! echo "$out" | grep -q "^184 \|^199 \|^194 "; then
    # present on the bus but not answering SMART: alert once per streak
    if ! grep -q "^unresp " "$SS"; then send "NAS USB disk ($dev) is attached but not answering SMART queries. It may be hung or failing."; echo "unresp 1" >> "$SS"; fi
    [ "${DRY:-}" = 1 ] && echo "usb $dev unresponsive" || echo "$(date '+%F %T') usb=$dev unresponsive" >> "$LOG"
    continue
  fi
  grep -v "^unresp " "$SS" > "$SS.tmp"; mv "$SS.tmp" "$SS"
  e2e=$(echo "$out" | awk '$1==184{print $NF}'); cto=$(echo "$out" | awk '$1==188{print $NF}')
  crc=$(echo "$out" | awk '$1==199{print $NF}'); st=$(echo "$out" | awk '$1==194{print $10}')
  e2e=${e2e:-0}; cto=${cto:-0}; crc=${crc:-0}; st=${st:--1}
  [ "${DRY:-}" = 1 ] && echo "ssd $dev temp=$st e2e=$e2e cmdtimeout=$cto crc=$crc" || echo "$(date '+%F %T') ssd=$dev temp=$st e2e=$e2e cmdtimeout=$cto crc=$crc" >> "$LOG"
  chg=""
  for pair in "e2e:End-to-End errors:$e2e" "cto:Command timeouts:$cto" "crc:Interface CRC errors:$crc"; do
    k=${pair%%:*}; rest=${pair#*:}; label=${rest%%:*}; cur=${rest##*:}
    old=$(grep "^$k " "$SS" | awk '{print $2}')
    if [ -n "$old" ] && [ "$cur" -gt "$old" ]; then chg="$chg $label $old->$cur (+$((cur - old)));"; fi
    grep -v "^$k " "$SS" > "$SS.tmp"; echo "$k $cur" >> "$SS.tmp"; mv "$SS.tmp" "$SS"
  done
  [ -n "$chg" ] && send "NAS SSD ($dev) counters rose:${chg} Its SMART health already reads FAILED, so treat this as an early warning and stop using it for anything important."
  if [ "$st" -ge 0 ]; then
    lv=$(level_of "$st" 60 70); pv=$(grep "^ssdtemp " "$SS" | awk '{print $2}'); pv=${pv:-0}
    [ "$lv" -gt "$pv" ] && send "NAS SSD ($dev) is at ${st}C (warn 60 / crit 70)."
    grep -v "^ssdtemp " "$SS" > "$SS.tmp"; echo "ssdtemp $lv" >> "$SS.tmp"; mv "$SS.tmp" "$SS"
  fi
done

# ---- USB disk presence: alert if a disk that was seen disappears, and when it comes back ----
UP="$STATE.usb"; touch "$UP"; ust=$(awk '{print $1}' "$UP"); uat=$(awk '{print $2}' "$UP"); uat=${uat:-0}
if [ "$found" = 1 ]; then
  [ "$ust" = gone ] && send "NAS USB disk is back (it was missing since $(date -d @"$uat" '+%F %T' 2>/dev/null))."
  echo "present $NOW" > "$UP"
elif [ "$ust" = present ]; then
  send "NAS USB disk has disappeared (last seen $(date -d @"$uat" '+%F %T' 2>/dev/null)). It may have dropped off the bus or lost power. Check the cable and enclosure."
  echo "gone $NOW $NOW" > "$UP"
elif [ "$ust" = gone ]; then
  lastalert=$(awk '{print $3}' "$UP"); lastalert=${lastalert:-0}
  if [ $((NOW - lastalert)) -ge 86400 ]; then
    send "NAS USB disk is still missing (since $(date -d @"$(awk '{print $2}' "$UP")" '+%F %T' 2>/dev/null)). Unplug on purpose? Run FORGET_USB=1 on the script to stop these reminders."
    echo "gone $(awk '{print $2}' "$UP") $NOW" > "$UP"
  fi
fi
[ "${TEST_ALERT:-}" = 1 ] && send "NAS temperature monitor test: CPU ${T[CPU]}C, sda ${T[sda]}C, sdb ${T[sdb]}C. Alerts at disk ${HDD_WARN}/${HDD_CRIT}C, CPU ${CPU_WARN}/${CPU_CRIT}C."
exit 0
