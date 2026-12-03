#!/usr/bin/env python3
"""Remove the stalled torrents found on 2026-11-09 (forced downloads, 0 seeds, <10% progress, 422-1403 days old).

Run on the NAS as root:   ssh schoerro-agent 'sudo python3 -' < docs/stalled-torrent-cleanup.py
Pass --dry-run to only list what would be removed.

Items the arr apps track are removed through their queue API (removeFromClient=true, blocklist=false,
skipRedownload=true) so Lidarr/Sonarr do not immediately re-search them; anything an app does not track
is deleted straight from qBittorrent. Nothing seeding or with progress is touched.
"""
import collections
import json
import re
import sys
import urllib.parse
import urllib.request

DRY = "--dry-run" in sys.argv
QB = "http://127.0.0.1:8090/api/v2"


def req(method, url, key=None, data=None):
    h = {"X-Api-Key": key} if key else {}
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers=h, data=data), timeout=60)


t = json.load(req("GET", QB + "/torrents/info"))
stuck = {x["hash"].upper(): x for x in t
         if x["state"] in ("forcedDL", "forcedMetaDL") and x["num_seeds"] == 0 and x["progress"] < 0.1}
print("stuck torrents:", len(stuck), collections.Counter(x["category"] for x in stuck.values()))
if DRY:
    for x in stuck.values():
        print(" ", x["category"], x["name"][:70])
    sys.exit(0)

via_arr = set()
for name, port, ver in (("lidarr", 8686, "v1"), ("sonarr", 8989, "v3")):
    key = re.search(r"<ApiKey>([^<]+)", open(f"/volume1/docker/{name}/config.xml").read()).group(1)
    q = json.load(req("GET", f"http://127.0.0.1:{port}/api/{ver}/queue?pageSize=500", key))["records"]
    n = 0
    for rec in q:
        did = (rec.get("downloadId") or "").upper()
        if did in stuck:
            url = (f"http://127.0.0.1:{port}/api/{ver}/queue/{rec['id']}"
                   "?removeFromClient=true&blocklist=false&skipRedownload=true")
            try:
                req("DELETE", url, key)
                n += 1
                via_arr.add(did)
            except Exception as e:  # keep going; leftovers are handled below
                print(name, "failed", rec["id"], e)
    print(name, "removed via queue API:", n)

left = [h for h in stuck if h not in via_arr]
print("not tracked by an arr queue:", len(left))
if left:
    data = urllib.parse.urlencode({"hashes": "|".join(h.lower() for h in left), "deleteFiles": "true"}).encode()
    req("POST", QB + "/torrents/delete", data=data)
    print("deleted directly from qBittorrent:", len(left))

t2 = json.load(req("GET", QB + "/torrents/info"))
print("after:", len(t2), collections.Counter(x["state"] for x in t2).most_common())
