#!/usr/bin/env python3
"""related_links.py -- DRY RUN: propose `related:` cross-links between captures using the existing Qdrant index.

Reads vectors already stored in the `second_brain` collection (no model load, no API cost, no writes anywhere).
For every capture note in scope (Reading List notes of LinkedIn / Bluesky / Email), it averages the note's chunk
vectors, asks Qdrant for the nearest chunks elsewhere in the vault, groups them by note, and keeps the best few that
clear a similarity threshold. Optionally also lists nearest Zotero items. Output is Markdown on stdout for review;
nothing touches the vault. A later apply step would only ADD wikilinks to an empty/existing `related:` field.

Run on the NAS (it needs the Docker network that Qdrant is on):
  sudo /usr/local/bin/docker run --rm --network zotero-search_default -v /tmp/related_links.py:/r.py \
      second-brain-index-indexer python3 /r.py --since-days 30 --zotero > proposals.md
"""
import argparse
import collections
import datetime
import math
import os
import sys

from qdrant_client import QdrantClient
from qdrant_client import models as qm

HOST = os.environ.get("QDRANT_HOST", "qdrant")
PORT = int(os.environ.get("QDRANT_PORT", "6333"))
VAULT_COLL = "second_brain"
ZOTERO_COLL = "zotero_library_v2"
# Noise for cross-linking: People notes (the author is already linked), Apple notes import, templates, review/lint
# notes, the digest-style newsletter blobs, and old draft versions.
EXCLUDE_PREFIXES = ("Resources/People/", "Apple notes/", "Templates/", "Review/", "Resources/Newsletters/", "nas-ops", "wiki/", "Daily/")
EXCLUDE_CONTAINS = ("/Previous versions/",)
SCOPE_DIRS = ("Resources/LinkedIn Posts/Reading List/", "Resources/Bluesky/Reading List/", "Resources/Email/Reading List/")


def mean_vec(vs):
    n = len(vs)
    m = [sum(v[i] for v in vs) / n for i in range(len(vs[0]))]
    norm = math.sqrt(sum(x * x for x in m)) or 1.0
    return [x / norm for x in m]


def link_for(payload):
    path = payload["path"][:-3] if payload["path"].endswith(".md") else payload["path"]
    head = payload.get("section_heading")
    if head and "/Activity/" in path:
        return "[[%s#%s]]" % (path, head)
    return "[[%s]]" % path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since-days", type=int, default=30, help="only notes whose date is within this many days (0 = all)")
    ap.add_argument("--threshold", type=float, default=0.66, help="minimum cosine similarity for a proposed link")
    ap.add_argument("--top", type=int, default=4, help="max proposed links per note")
    ap.add_argument("--zotero", action="store_true", help="also list nearest Zotero items")
    ap.add_argument("--limit-notes", type=int, default=0, help="stop after N notes (testing)")
    a = ap.parse_args()

    c = QdrantClient(host=HOST, port=PORT, timeout=120)
    cutoff = (datetime.date.today() - datetime.timedelta(days=a.since_days)).isoformat() if a.since_days else ""
    notes = collections.defaultdict(lambda: {"vecs": [], "payload": None})
    offset = None
    while True:
        pts, offset = c.scroll(VAULT_COLL, limit=256, offset=offset, with_payload=True, with_vectors=True,
                               scroll_filter=qm.Filter(must=[qm.FieldCondition(key="source", match=qm.MatchAny(any=["linkedin", "bluesky", "email"]))]))
        for p in pts:
            path = p.payload.get("path", "")
            if path.startswith(SCOPE_DIRS) and (not cutoff or (p.payload.get("date") or "") >= cutoff):
                notes[path]["vecs"].append(p.vector)
                notes[path]["payload"] = notes[path]["payload"] or p.payload
        if offset is None:
            break
    print("# Proposed `related:` links (dry run)\n")
    print("Generated %s from `%s`. %d capture notes in scope (since %s), threshold %.2f, up to %d links each. "
          "Nothing was written to the vault.\n" % (datetime.date.today().isoformat(), VAULT_COLL, len(notes), cutoff or "the beginning", a.threshold, a.top))
    stats = collections.Counter()
    for i, (path, d) in enumerate(sorted(notes.items(), key=lambda x: x[1]["payload"].get("date") or "", reverse=True)):
        if a.limit_notes and i >= a.limit_notes:
            break
        q = mean_vec(d["vecs"])
        res = c.query_points(VAULT_COLL, query=q, limit=60, with_payload=True,
                             query_filter=qm.Filter(must_not=[qm.FieldCondition(key="path", match=qm.MatchValue(value=path))]))
        best = {}
        for r in res.points:
            pp = r.payload["path"]
            if pp.startswith(EXCLUDE_PREFIXES) or any(x in pp for x in EXCLUDE_CONTAINS):
                continue
            if pp not in best or r.score > best[pp][0]:
                best[pp] = (r.score, r.payload)
        props = [(s, pl) for s, pl in sorted(best.values(), key=lambda x: -x[0]) if s >= a.threshold][: a.top]
        stats["notes"] += 1
        stats["with_links"] += 1 if props else 0
        stats["links"] += len(props)
        title = d["payload"].get("title") or path
        print("## %s" % title)
        print("`%s`  (%s)\n" % (path, d["payload"].get("date")))
        if props:
            for s, pl in props:
                print("- %.2f  %s  _%s_ -- %s" % (s, link_for(pl), pl.get("source"), (pl.get("title") or "")[:80]))
        else:
            print("- (no neighbour above threshold)")
        if a.zotero:
            zr = c.query_points(ZOTERO_COLL, query=q, limit=12, with_payload=True)
            seen, zl = set(), []
            for r in zr.points:
                key = r.payload.get("item_key") or r.payload.get("title")
                if key in seen or r.score < a.threshold - 0.02:
                    continue
                seen.add(key)
                zl.append((r.score, r.payload))
            for s, pl in zl[:2]:
                print("- %.2f  Zotero: %s  %s" % (s, (pl.get("title") or "")[:90], pl.get("zotero_link") or pl.get("link") or ""))
        print()
    print("---\nSummary: %d notes, %d with at least one proposed link, %d links in total." % (stats["notes"], stats["with_links"], stats["links"]), file=sys.stderr)


if __name__ == "__main__":
    main()
