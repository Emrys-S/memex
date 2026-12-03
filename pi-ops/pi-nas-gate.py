#!/usr/bin/python3 -I
"""Approval gate on the NAS for commands from the Raspberry Pi.

Installed root-owned as /usr/local/bin/pi-nas-gate. The Pi's SSH key can only run it:

    restrict,command="/usr/bin/sudo -n /usr/local/bin/pi-nas-gate run \"$SSH_ORIGINAL_COMMAND\""

Each command is held until the owner taps a button on Telegram (once, for WINDOW_S, or deny).
The approved command then runs as RUN_AS with that account's usual rights, so approval means
full control. Anything unexpected refuses. The Pi only ever controls the command string.

    sudo pi-nas-gate setup    store the approvals bot (hidden token prompt)
    sudo pi-nas-gate close    end an open window now

From the Pi, the commands `gate-status` and `gate-close` need no approval.
"""
import fcntl
import getpass
import json
import os
import pwd
import re
import secrets
import subprocess
import sys
import time
import unicodedata
import urllib.request

DIR = "/usr/local/etc/pi-nas-gate"     # root only: token, window, log
RUN_AS = "claude-agent"
WAIT_S = 120                           # how long a request waits for a tap
WINDOW_S = 30 * 60
COOLDOWN_S = 5 * 60                    # after Deny, refuse without asking again
MAX_CHARS = 2500                       # longer cannot be reviewed on a phone: refuse
REFUSED = 77


class Refused(Exception):
    pass


def path(name):
    return os.path.join(DIR, name)


def log(decision, command=""):
    with open(path("gate.log"), "a") as f:
        f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "decision": decision,
                            "command": command}) + "\n")


def visible(text):
    """Show control and direction-changing characters instead of letting them act."""
    return "".join(c if c in "\n\t" or unicodedata.category(c)[0] != "C"
                   else "\\u%04x" % ord(c) for c in text)


def until(name):
    try:
        with open(path(name)) as f:
            return float(f.read())
    except (OSError, ValueError):
        return 0.0


def set_until(name, when):
    with open(path(name), "w") as f:
        f.write(str(when))


def window_open():
    left = until("window") - time.time()
    return 0 < left <= WINDOW_S


def close_window():
    try:
        os.remove(path("window"))
    except FileNotFoundError:
        pass


def load_config():
    try:
        with open(path("config.json")) as f:
            c = json.load(f)
        return {"token": str(c["token"]), "owner": int(c["owner"])}
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused("the approval bot is not set up")


def telegram(token, method, http_timeout=30, **params):
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}",
                                 data=json.dumps(params).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=http_timeout) as r:
            body = json.load(r)
    except Exception as e:   # never let the URL, which holds the token, reach the output
        raise Refused(f"Telegram {method} failed ({type(e).__name__})")
    if not body.get("ok"):
        raise Refused(f"Telegram {method} was rejected")
    return body["result"]


def ask(config, command):
    """Send the request and wait. Returns 'once' or 'window'; raises Refused otherwise."""
    if until("cooldown") > time.time():
        raise Refused("a request was just denied; try again in a few minutes")
    shown = visible(command)
    if len(shown) > MAX_CHARS:
        raise Refused(f"command is longer than {MAX_CHARS} characters; split it up")
    token, owner = config["token"], config["owner"]
    nonce = secrets.token_hex(8)
    buttons = [[{"text": "Approve once", "callback_data": f"once:{nonce}"}],
               [{"text": f"Approve {WINDOW_S // 60} min", "callback_data": f"window:{nonce}"}],
               [{"text": "Deny", "callback_data": f"deny:{nonce}"}]]
    head = "The Pi asks to run this on the NAS with full control:"
    msg = telegram(token, "sendMessage", chat_id=owner, text=f"{head}\n\n{shown}",
                   reply_markup={"inline_keyboard": buttons}, disable_web_page_preview=True)
    choice, offset, deadline = None, 0, time.time() + WAIT_S
    try:
        while choice is None and time.time() < deadline:
            wait = max(1, min(20, int(deadline - time.time())))
            for u in telegram(token, "getUpdates", http_timeout=wait + 15, offset=offset,
                              timeout=wait, allowed_updates=["callback_query"]):
                offset = u["update_id"] + 1
                q = u.get("callback_query") or {}
                kind, _, got = str(q.get("data", "")).partition(":")
                if (got != nonce or (q.get("from") or {}).get("id") != owner
                        or kind not in ("once", "window", "deny")
                        or (q.get("message") or {}).get("message_id") != msg["message_id"]):
                    continue
                choice = kind
                telegram(token, "answerCallbackQuery", callback_query_id=q["id"])
                break
        if offset:   # mark what we read as handled
            telegram(token, "getUpdates", offset=offset, timeout=0)
    finally:
        result = {"once": "Approved once", "window": f"Approved for {WINDOW_S // 60} minutes",
                  "deny": "Denied", None: "Not answered: nothing was run"}[choice]
        try:   # replaces the buttons with the outcome
            telegram(token, "editMessageText", chat_id=owner, message_id=msg["message_id"],
                     text=f"{result} ({time.strftime('%H:%M')})\n\n{shown}")
        except Refused:
            pass
    if choice == "deny":
        set_until("cooldown", time.time() + COOLDOWN_S)
        raise Refused("denied")
    if choice is None:
        raise Refused("no answer in time")
    return choice


def execute(command):
    """Run the approved command as RUN_AS, passing stdin and output straight through."""
    user = pwd.getpwnam(RUN_AS)

    def drop():
        os.initgroups(user.pw_name, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)

    env = {"HOME": user.pw_dir, "USER": user.pw_name, "LOGNAME": user.pw_name, "SHELL": "/bin/sh",
           "PATH": "/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8"}
    cwd = user.pw_dir if os.path.isdir(user.pw_dir) else "/"
    return subprocess.call(["/bin/sh", "-c", command], preexec_fn=drop, env=env, cwd=cwd)


def run(command):
    if command == "gate-status":
        left = until("window") - time.time()
        print(f"open for {int(left // 60)} more minutes" if window_open() else "closed")
        return 0
    if command == "gate-close":
        close_window()
        log("closed by the Pi")
        print("closed")
        return 0
    try:
        if not command.strip():
            raise Refused("give a command; there is no interactive shell")
        with open(path("lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)   # one question at a time
            config = load_config()
            if window_open():
                decision = "window already open"
                try:   # a quiet record on the phone of what runs inside a window
                    telegram(config["token"], "sendMessage", http_timeout=10, chat_id=config["owner"],
                             text="ran: " + visible(command)[:500], disable_notification=True,
                             disable_web_page_preview=True)
                except Refused:
                    pass
            else:
                decision = ask(config, command)
                if decision == "window":
                    set_until("window", time.time() + WINDOW_S)
        log(decision, command)
    except Exception as e:
        why = str(e) if isinstance(e, Refused) else f"internal error ({type(e).__name__})"
        try:
            log(f"refused: {why}", command[:MAX_CHARS])
        except OSError:
            pass
        print(f"pi-nas-gate refused: {why}", file=sys.stderr)
        return REFUSED
    return execute(command)


def setup():
    token = getpass.getpass("Paste the approvals bot token (hidden), then Enter: ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        sys.exit("That does not look like a bot token.")
    updates = telegram(token, "getUpdates", timeout=0, allowed_updates=["message"])
    people = [u["message"]["from"] for u in updates
              if u.get("message", {}).get("chat", {}).get("type") == "private"]
    if not people:
        sys.exit("No message found. Send the new bot a message, then run this again.")
    if len({p["id"] for p in people}) != 1:
        sys.exit("More than one person has messaged this bot. Make a fresh bot.")
    owner = people[-1]
    name = " ".join(filter(None, [owner.get("first_name"), owner.get("last_name")]))
    if input(f"Only {visible(name)} will be able to approve. Is that you? [y/N] ").strip().lower() != "y":
        sys.exit("Nothing saved.")
    fd = os.open(path("config.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "owner": owner["id"]}, f)
    close_window()
    telegram(token, "sendMessage", chat_id=owner["id"], text="NAS approvals are connected.")
    print("Saved. Check Telegram for the test message.")
    return 0


def main(argv):
    if os.geteuid() != 0:
        sys.exit("must run as root")
    os.umask(0o077)
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)
    if argv[:1] == ["run"] and len(argv) == 2:
        os.umask(0o022)
        return run(argv[1])
    if argv == ["setup"]:
        return setup()
    if argv == ["close"]:
        close_window()
        log("closed on the NAS")
        return 0
    sys.exit("usage: pi-nas-gate run <command> | setup | close")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
