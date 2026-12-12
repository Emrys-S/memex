#!/usr/bin/env python3
"""stray_suggest.py -- suggest a folder for loose notes that stray_notes.py could not place, from where their most
similar filed notes live (built 2026-12-11).

For each loose note with no proposal (stray_notes.scan's `other` list) it averages the note's chunk vectors already
stored in Qdrant's `second_brain` collection (no model load, no API cost), asks for the nearest chunks, keeps the best
chunk per note, and lets the nearest filed notes vote for their folder. Only notes under VOTER_PREFIXES vote: the
places a loose note can be filed, not captures, People notes or other loose notes. A folder is suggested only when it
wins clearly (see `vote`). The result goes to DATA/suggestions.json, which `stray_notes.py --job` reads on its next run
and turns into unticked, editable move lines. Nothing in the vault is written.

Run on the NAS in the indexer image (it needs qdrant-client and the Docker network Qdrant is on), BEFORE stray_notes.py:
  sudo /usr/local/bin/docker run --rm --network zotero-search_default \
      -v "/volume1/.../Obsidian Vault":/vault:ro -v /volume1/.../stray-notes-data:/data -v /path/to/stray-notes:/s \
      second-brain-index-indexer python3 /s/stray_suggest.py --vault /vault --data /data
  --dry-run   print each note's neighbours and the decision, write nothing (use it to tune --floor / --min-share)
"""
import argparse
import collections
import datetime
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stray_notes as sn  # noqa: E402

HOST = os.environ.get("QDRANT_HOST", "qdrant")
PORT = int(os.environ.get("QDRANT_PORT", "6333"))
COLL = "second_brain"
VOTER_PREFIXES = ("Projects/", "Resources/Meeting Notes/", "Personal/")
# Folders too broad to be a useful destination on their own.
TOO_BROAD = {"", "Projects"}


def folder_of(path):
    """The destination a neighbour votes for: its folder, with draft-history folders folded into their parent, any
    event subfolder of Meeting Notes folded into Meeting Notes, and at most three levels kept."""
    parts = [x for x in os.path.dirname(path).split("/") if x and x != "Previous versions"]
    if parts[:2] == ["Resources", "Meeting Notes"]:
        return "Resources/Meeting Notes"
    return "/".join(parts[:3])


def vote(neighbours, floor=0.6, min_share=0.6, min_votes=2):
    """neighbours: [(path, score)], best chunk per note, best first. Only neighbours at or above `floor` vote, one vote
    weighted by score each. The leading folder wins if it holds at least `min_share` of the weighted vote and at least
    `min_votes` notes; otherwise None. Returns {folder, best, share, votes, voters, neighbours}."""
    voters = [(p, s) for p, s in neighbours if s >= floor and folder_of(p) not in TOO_BROAD]
    if not voters:
        return None
    tally, count, members = collections.Counter(), collections.Counter(), collections.defaultdict(list)
    for p, s in voters:
        f = folder_of(p)
        tally[f] += s
        count[f] += 1
        members[f].append((p, round(s, 3)))
    folder, weight = tally.most_common(1)[0]
    share = weight / sum(tally.values())
    if share < min_share or count[folder] < min_votes:
        return None
    return {"folder": folder, "best": round(members[folder][0][1], 3), "share": round(share, 3),
            "votes": count[folder], "voters": len(voters), "neighbours": members[folder][:3]}


def mean_vec(vs):
    n = len(vs)
    m = [sum(v[i] for v in vs) / n for i in range(len(vs[0]))]
    norm = math.sqrt(sum(x * x for x in m)) or 1.0
    return [x / norm for x in m]


def note_vectors(c, qm, rel):
    vecs, offset = [], None
    while True:
        pts, offset = c.scroll(COLL, limit=256, offset=offset, with_vectors=True, with_payload=False,
                               scroll_filter=qm.Filter(must=[qm.FieldCondition(key="path", match=qm.MatchValue(value=rel))]))
        vecs += [p.vector for p in pts]
        if offset is None:
            return vecs


def neighbours_for(c, qm, rel, vecs, top):
    res = c.query_points(COLL, query=mean_vec(vecs), limit=80, with_payload=True,
                         query_filter=qm.Filter(must_not=[qm.FieldCondition(key="path", match=qm.MatchValue(value=rel))]))
    best = {}
    for r in res.points:
        p = r.payload.get("path", "")
        if p.startswith(VOTER_PREFIXES) and (p not in best or r.score > best[p]):
            best[p] = r.score
    return sorted(best.items(), key=lambda x: -x[1])[:top]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", default=os.environ.get("VAULT", "/vault"))
    ap.add_argument("--data", default=os.environ.get("DATA", "/data"))
    ap.add_argument("--top", type=int, default=10, help="nearest filed notes considered per loose note")
    ap.add_argument("--floor", type=float, default=0.6, help="minimum similarity for a neighbour to vote")
    ap.add_argument("--min-share", type=float, default=0.6, help="winning folder's minimum share of the weighted vote")
    ap.add_argument("--min-votes", type=int, default=2, help="minimum number of neighbours in the winning folder")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    from qdrant_client import QdrantClient
    from qdrant_client import models as qm

    c = QdrantClient(host=HOST, port=PORT, timeout=120)
    props, other, _secret = sn.scan(a.vault)
    sn.same_day(a.vault, props, other)          # a note the same-day pass places needs no vote
    out, stats = {}, collections.Counter()
    for p in other:
        rel = p["rel"]
        vecs = note_vectors(c, qm, rel)
        if not vecs:
            stats["not indexed"] += 1
            print("%s: not in the index yet" % rel)
            continue
        nbs = neighbours_for(c, qm, rel, vecs, a.top)
        v = vote(nbs, a.floor, a.min_share, a.min_votes)
        stats["suggested" if v else "no clear folder"] += 1
        print("%s: %s" % (rel, "-> %s (best %.2f, share %.2f, %d/%d votes)" % (v["folder"], v["best"], v["share"], v["votes"], v["voters"]) if v else "no clear folder"))
        if a.dry_run:
            for n, s in nbs:
                print("    %.3f  %s" % (s, n))
        if v:
            v["mtime"] = int(os.stat(os.path.join(a.vault, rel)).st_mtime)
            out[rel] = v
    if not a.dry_run:
        os.makedirs(a.data, exist_ok=True)
        path = os.path.join(a.data, sn.SUGGESTIONS_FILE)
        tmp = path + ".tmp"
        json.dump({"generated": datetime.datetime.now().isoformat(timespec="seconds"),
                   "params": {"top": a.top, "floor": a.floor, "min_share": a.min_share, "min_votes": a.min_votes},
                   "suggestions": out}, open(tmp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        os.replace(tmp, path)
    print("stray-suggest: %d unplaced note(s): %s%s" % (len(other), ", ".join("%d %s" % (n, k) for k, n in sorted(stats.items())) or "nothing to do",
                                                       " (dry run)" if a.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
