#!/bin/bash
# Run on the Pi in a real terminal:  ssh -t pi 'bash set-telegram.sh'
# First create a bot with @BotFather and send it any message from your account.
# Stores its token and your chat ID for pi-notify; the token is never shown.
set -euo pipefail

read -r -s -p "Paste the new bot's token (hidden), then Enter: " token
echo
[[ "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || { echo "That does not look like a bot token." >&2; exit 1; }

# The URL goes to curl on stdin so the token never appears in the process list.
chat=$(curl -sS --max-time 20 -K - <<< "url = \"https://api.telegram.org/bot${token}/getUpdates\"" |
    python3 -c 'import json,sys
ids=[u["message"]["chat"]["id"] for u in json.load(sys.stdin).get("result",[])
     if u.get("message",{}).get("chat",{}).get("type")=="private"]
print(ids[-1] if ids else "")')
[ -n "$chat" ] || { echo "No message found. Send your new bot a message, then run this again." >&2; exit 1; }

umask 077
mkdir -p "$HOME/.config/pi-alerts"
printf 'TELEGRAM_BOT_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\n' "$token" "$chat" > "$HOME/.config/pi-alerts/telegram.env"
"$HOME/bin/pi-notify" "Pi alerts are connected."
echo "Done. Check Telegram for the test message."
