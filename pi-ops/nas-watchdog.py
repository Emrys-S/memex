#!/usr/bin/env python3
"""Pi watchdog for the NAS (schoerro). Runs every 5 min from a systemd timer.

Alerts via pi-notify (Telegram) on state change only: a check must fail
FAIL_AFTER runs in a row before the first alert, recovery is announced, and a
still-failing check is repeated every REMIND_S. A daily heartbeat (HEARTBEAT_HOUR)
proves the watchdog itself is alive -- no heartbeat message means the Pi is down.

--dry-run prints the results without sending messages or saving state.
"""
import json, os, socket, subprocess, sys, time, urllib.request, datetime

# The NAS's addresses are kept out of the repo: NAS_LAN= and NAS_TS= lines in CONF.
CONF = os.path.expanduser("~/.config/pi-alerts/watchdog.env")
def load_conf(path=CONF):
    try:
        with open(path) as f:
            return dict(l.strip().split("=", 1) for l in f if "=" in l and not l.startswith("#"))
    except OSError:
        return {}
_conf = load_conf()
NAS_LAN = _conf.get("NAS_LAN", "")
NAS_TS = _conf.get("NAS_TS", "")
SSH_KEY = os.path.expanduser("~/.ssh/id_ed25519_nas_watch")
STATE_FILE = os.path.expanduser("~/status/watchdog.json")
EXPECTED_FILE = os.path.expanduser("~/.config/pi-alerts/expected-containers.txt")
MIRROR_OK = os.path.expanduser("~/status/mirror.ok")
# Written once the deep report has worked; after that, losing it is a fault.
DEEP_SEEN = os.path.expanduser("~/status/deep-report-seen")
DOCKER_ROOT = "/volume1/@docker"
MIRROR_DIR = "/mnt/pidrive"   # drive checks only run once this folder exists
FAIL_AFTER = 2          # consecutive failing runs before alerting (~10 min)
REMIND_S = 6 * 3600
HEARTBEAT_HOUR = 9
VOL_PCT_MAX, MEM_MIN_MB, LOAD_MAX = 90, 300, 12.0

HTTP_CHECKS = {  # name: (port, path, accepted status codes)
    "librechat": (3080, "/", {200}),
    "plex": (32400, "/identity", {200}),
    "qdrant": (6333, "/healthz", {200}),
    "dsm-web": (5000, "/", {200, 302}),
    "radarr": (7878, "/", {200, 302, 401}),
    "sonarr": (8989, "/", {200, 302, 401}),
}

def notify(msg):
    try:
        subprocess.run(["pi-notify", msg], check=True, timeout=40)
        return True
    except Exception as e:
        print(f"notify failed: {e}", file=sys.stderr)
        return False

def tcp(host, port, timeout=5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False

def http_status(port, path):
    try:
        req = urllib.request.Request(f"http://{NAS_LAN}:{port}{path}")
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k): return None
        opener = urllib.request.build_opener(NoRedirect)
        return opener.open(req, timeout=8).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None

def ping(host):
    return subprocess.run(["ping", "-c", "2", "-W", "2", host], capture_output=True).returncode == 0

def ts_ping(host):
    r = subprocess.run(["tailscale", "ping", "--c", "1", "--timeout=6s", host], capture_output=True, text=True)
    return r.returncode == 0

def deep_report():
    """Forced-command report from the NAS; None if the key isn't authorised/reachable."""
    if not os.path.exists(SSH_KEY):
        return None
    try:
        r = subprocess.run(
            ["ssh", "-i", SSH_KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
             "-o", "StrictHostKeyChecking=accept-new", f"claude-agent@{NAS_LAN}"],
            capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:   # a hung NAS must raise an alert, not crash us
        return None
    if r.returncode != 0 or "ts=" not in r.stdout:
        return None
    kv, ctrs = {}, {}
    for line in r.stdout.splitlines():
        if line.startswith("ctr|"):
            _, name, state, status = line.split("|", 3)
            ctrs[name] = (state, status)
        elif "=" in line:
            k, v = line.split("=", 1); kv[k] = v
    return kv, ctrs

def run_checks():
    """Return {check_name: None-if-ok | problem string}."""
    res = {}
    lan_up = ping(NAS_LAN)
    res["nas-lan-ping"] = None if lan_up else f"NAS {NAS_LAN} does not answer ping"
    ssh_up = lan_up and tcp(NAS_LAN, 22)
    res["nas-ssh-port"] = None if (ssh_up or not lan_up) else "NAS answers ping but SSH (22) is closed"
    if lan_up:
        res["nas-tailnet"] = None if ts_ping(NAS_TS) else \
            "NAS is up on the LAN but not reachable over Tailscale (tailscale container down?)"
        for name, (port, path, ok) in HTTP_CHECKS.items():
            code = http_status(port, path)
            res[f"http-{name}"] = None if code in ok else f"{name} :{port}{path} returned {code}"
    deep_note = "no deep check (key not authorised)"
    if ssh_up:
        d = deep_report()
        if d is None:
            # Silent until it has worked once (key not authorised yet).
            res["deep-report"] = "NAS accepts SSH but the health report fails (hung or overloaded?)" \
                if os.path.exists(DEEP_SEEN) else None
        else:
            res["deep-report"] = None
            os.makedirs(os.path.dirname(DEEP_SEEN), exist_ok=True)
            open(DEEP_SEEN, "a").close()
            deep_note = "deep check ok"
            kv, ctrs = d
            res["nas-docker-root"] = None if kv.get("docker_root") == DOCKER_ROOT else \
                f"Docker root is '{kv.get('docker_root')}', expected {DOCKER_ROOT}"
            res["nas-qbt-netns"] = None if kv.get("qbt_netns_ok") != "0" else \
                "qbittorrent's network is stale (gluetun was recreated) -- recreate qbittorrent"
            expected = []
            if os.path.exists(EXPECTED_FILE):
                expected = [l.strip() for l in open(EXPECTED_FILE) if l.strip() and not l.startswith("#")]
            bad = []
            for name in expected:
                st = ctrs.get(name)
                if st is None: bad.append(f"{name}: missing")
                elif st[0] != "running": bad.append(f"{name}: {st[0]}")
                elif "unhealthy" in st[1] or "Restarting" in st[1]: bad.append(f"{name}: {st[1]}")
            res["nas-containers"] = None if not bad else "containers not OK -> " + "; ".join(bad)
            def num(k, default=0.0):
                try: return float(kv.get(k, default))
                except ValueError: return default
            res["nas-vol1-space"] = None if num("vol1_pct") < VOL_PCT_MAX else f"/volume1 is {kv.get('vol1_pct')}% full"
            res["nas-memory"] = None if num("mem_avail_mb", 9999) > MEM_MIN_MB else f"NAS available memory only {kv.get('mem_avail_mb')} MB"
            res["nas-load"] = None if num("load1") < LOAD_MAX else f"NAS load average {kv.get('load1')}"
    # --- Pi self-checks ---
    mirror_set_up = os.path.isdir(MIRROR_DIR)
    if mirror_set_up:
        res["pi-drive"] = None if os.path.ismount(MIRROR_DIR) else f"{MIRROR_DIR} is not mounted"
        try:
            st = os.statvfs(MIRROR_DIR); free = st.f_bavail / max(st.f_blocks, 1) * 100
            res["pi-drive-space"] = None if free > 5 else f"Pi drive only {free:.1f}% free"
        except OSError:
            res["pi-drive-space"] = "Pi drive not readable"
    thr = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.strip()
    try:
        val = int(thr.split("=")[1], 16)
        res["pi-power"] = None if (val & 0x5) == 0 else f"Pi under-voltage/throttled right now ({thr}) -- check power supply"
    except Exception:
        res["pi-power"] = None
    try:
        if not mirror_set_up: raise OSError
        age_h = (time.time() - os.path.getmtime(MIRROR_OK)) / 3600
        res["pi-mirror"] = None if age_h < 30 else f"backup mirror last succeeded {age_h:.0f}h ago"
    except OSError:
        res["pi-mirror"] = None  # never succeeded yet (first run still in progress)
    return res, deep_note

def main():
    if not (NAS_LAN and NAS_TS):
        sys.exit(f"set NAS_LAN and NAS_TS in {CONF}")
    if "--dry-run" in sys.argv:
        results, deep_note = run_checks()
        for name, problem in results.items():
            print(f"{'FAIL' if problem else 'ok':4}  {name}  {problem or ''}")
        print(deep_note)
        return
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    try: state = json.load(open(STATE_FILE))
    except Exception: state = {}
    now = time.time()
    results, deep_note = run_checks()
    checks = state.setdefault("checks", {})
    for name, problem in results.items():
        c = checks.setdefault(name, {"fails": 0, "alerted": 0, "since": None})
        if problem is None:
            if c["alerted"]:
                notify(f"✅ Recovered: {name} (was down since {datetime.datetime.fromtimestamp(c['since']):%a %H:%M})")
            c.update(fails=0, alerted=0, since=None)
        else:
            c["fails"] += 1
            if c["since"] is None: c["since"] = now
            if c["fails"] >= FAIL_AFTER and (not c["alerted"] or now - c["alerted"] >= REMIND_S):
                first = not c["alerted"]
                if notify(f"{'🔴' if first else '🔁 still failing:'} {name}: {problem}"):
                    c["alerted"] = now
    # daily heartbeat
    dt = datetime.datetime.now()
    today = dt.strftime("%Y-%m-%d")
    if dt.hour >= HEARTBEAT_HOUR and state.get("heartbeat") != today:
        failing = [n for n, p in results.items() if p]
        mirror = open(MIRROR_OK).read().strip() if os.path.exists(MIRROR_OK) else "backup mirror: not set up"
        msg = (f"💚 Pi watchdog daily: {len(results) - len(failing)}/{len(results)} checks OK ({deep_note})\n{mirror}"
               if not failing else f"🟠 Pi watchdog daily: failing -> {', '.join(failing)}")
        if notify(msg): state["heartbeat"] = today
    json.dump(state, open(STATE_FILE, "w"))
    print(json.dumps({"ok": sum(1 for p in results.values() if p is None), "failing": {n: p for n, p in results.items() if p}}, indent=1))

if __name__ == "__main__":
    main()
