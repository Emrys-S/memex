#!/usr/bin/env python3
"""Add an item (and optionally a file) to the personal Zotero library via the web API.

Works with Zotero closed. The write key lives in the macOS Keychain (service "zotero-write-key"),
never in this repo or in chat.

  python3 zotero_add.py --check
  python3 zotero_add.py --title "..." --author "Cepei" --date 2026-05-05 --url https://... \
      --download-url https://.../file.pdf --collection "AI Governance" [--type report] [--dry-run]
  python3 zotero_add.py --title "..." --file ~/Downloads/paper.docx --collection "AI Governance"

Item types: report (default), webpage, journalArticle, book, etc. Zotero desktop picks the item up
on its next sync, and the NAS indexer on its next 12-hourly poll.
"""
import argparse, hashlib, json, mimetypes, os, subprocess, sys, tempfile, urllib.parse, urllib.request, uuid

API = "https://api.zotero.org"


def keychain_key():
    r = subprocess.run(["security", "find-generic-password", "-a", os.environ["USER"], "-s", "zotero-write-key", "-w"],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit("No key in Keychain. Store it with:\n  security add-generic-password -a \"$USER\" -s zotero-write-key -w")
    return r.stdout.strip()


def call(method, path, key, body=None, headers=None, raw_url=False):
    h = {"Zotero-API-Key": key, "Zotero-API-Version": "3"}
    h.update(headers or {})
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        body = body.encode()
    req = urllib.request.Request(path if raw_url else API + path, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read().decode()
            return r.status, (json.loads(data) if data and data.lstrip()[0] in "[{" else data), r.headers
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code} from {path}: {e.read().decode()[:400]}")


def find_collection(uid, key, name):
    hits, start = [], 0
    while True:
        _, page, hdr = call("GET", f"/users/{uid}/collections?limit=100&start={start}", key)
        hits += [c for c in page if c["data"]["name"].lower() == name.lower()]
        start += 100
        if start >= int(hdr.get("Total-Results", 0)):
            break
    if len(hits) != 1:
        sys.exit(f"Collection '{name}': {len(hits)} matches (need exactly 1)")
    return hits[0]["key"]


def upload(uid, key, parent, path):
    data = open(path, "rb").read()
    name = os.path.basename(path)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    _, res, _ = call("POST", f"/users/{uid}/items", key,
                     [{"itemType": "attachment", "linkMode": "imported_file", "parentItem": parent,
                       "title": name, "contentType": ctype, "filename": name}],
                     {"Zotero-Write-Token": uuid.uuid4().hex})
    att = res["successful"]["0"]["key"]
    form = urllib.parse.urlencode({"md5": hashlib.md5(data).hexdigest(), "filename": name, "filesize": len(data),
                                   "mtime": int(os.path.getmtime(path) * 1000)})
    _, auth, _ = call("POST", f"/users/{uid}/items/{att}/file", key, form,
                      {"Content-Type": "application/x-www-form-urlencoded", "If-None-Match": "*"})
    if isinstance(auth, dict) and auth.get("exists"):
        return att
    req = urllib.request.Request(auth["url"], data=auth["prefix"].encode("latin1") + data + auth["suffix"].encode("latin1"),
                                 headers={"Content-Type": auth["contentType"]}, method="POST")
    urllib.request.urlopen(req, timeout=300).read()
    call("POST", f"/users/{uid}/items/{att}/file", key, "upload=" + auth["uploadKey"],
         {"Content-Type": "application/x-www-form-urlencoded", "If-None-Match": "*"})
    return att


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--title")
    ap.add_argument("--type", default="report")
    ap.add_argument("--author", action="append", default=[], help="organisation or 'Last, First'; repeatable")
    ap.add_argument("--date", default="")
    ap.add_argument("--url", default="")
    ap.add_argument("--abstract", default="")
    ap.add_argument("--institution", default="")
    ap.add_argument("--collection", default="")
    ap.add_argument("--file")
    ap.add_argument("--download-url")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    key = keychain_key()
    _, me, _ = call("GET", "/keys/current", key)
    uid = me["userID"]
    acc = me["access"].get("user", {})
    if a.check:
        print(f"userID {uid}; library={acc.get('library')} write={acc.get('write')} files={acc.get('files')}")
        print("groups:", me["access"].get("groups", "none"))
        return
    if not acc.get("write"):
        sys.exit("Key has no write access to the personal library.")
    if not a.title:
        sys.exit("--title is required")

    path = a.file
    if a.download_url:
        path = os.path.join(tempfile.mkdtemp(), os.path.basename(urllib.parse.urlparse(a.download_url).path) or "download")
        urllib.request.urlretrieve(a.download_url, path)
        a.url = a.url or a.download_url

    item = {"itemType": a.type, "title": a.title, "date": a.date, "url": a.url, "abstractNote": a.abstract,
            "creators": [{"creatorType": "author", "name": x} if "," not in x else
                         {"creatorType": "author", "lastName": x.split(",")[0].strip(), "firstName": x.split(",")[1].strip()}
                         for x in a.author]}
    if a.institution:
        item["institution"] = a.institution
    if a.collection:
        item["collections"] = [find_collection(uid, key, a.collection)]
    if a.dry_run:
        print(json.dumps(item, indent=2), "\nfile:", path)
        return
    _, res, _ = call("POST", f"/users/{uid}/items", key, [item], {"Zotero-Write-Token": uuid.uuid4().hex})
    if res.get("failed"):
        sys.exit(f"Failed: {res['failed']}")
    parent = res["successful"]["0"]["key"]
    print("created item", parent)
    if path:
        print("attached file", upload(uid, key, parent, path))


main()
