#!/usr/bin/env python3
"""related_job.py -- the daily NAS job that keeps `related:` cross-links up to date (built 2026-11-10).

Each run:
  1. applies any links you ticked in Review/Related links to review.md (and tidies the applied lines away);
  2. finds capture notes (Reading List notes of LinkedIn / Bluesky / Email) from the last --since-days that this job
     has not processed yet and that are already in the Qdrant index;
  3. for each, proposes neighbours from the existing vectors (see related_links.py): links scoring >= --apply-at are
     added straight to the note's `related:` / `related_zotero:`; links from --floor up to --apply-at are queued as
     unticked lines in the review note.
A proposal is only ever made once (state.json `seen`), so a link you decline is never offered again, and a link that
was applied is never re-added. Edits are additive; the original of every touched note is copied to --backup first.

Runs inside the second-brain-index-indexer image (see related-links-run.sh). Stdlib + qdrant-client only.
  --dry-run   compute and print, write nothing
  --seed-from proposals.md   one-off: mark the notes/links of the manual 2026-11-10 run as already handled
"""
import argparse
import collections
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apply_related as ar  # noqa: E402

VAULT = os.environ.get("VAULT", "/vault")
DATA = os.environ.get("DATA", "/data")
REVIEW_REL = "Review/Related links to review.md"
SCOPE_DIRS = ("Resources/LinkedIn Posts/Reading List/", "Resources/Bluesky/Reading List/", "Resources/Email/Reading List/")
EXCLUDE_PREFIXES = ("Resources/People/", "Apple notes/", "Templates/", "Review/", "Resources/Newsletters/", "nas-ops", "wiki/", "Daily/")
EXCLUDE_CONTAINS = ("/Previous versions/",)

REVIEW_HEAD = """---
type: review-queue
tags:
  - related-links
---

# Related links to review

Cross-link proposals that scored between {floor:.2f} and {thr:.2f} (higher ones are applied automatically). Tick the ones you want; the daily job applies ticked lines and then removes them from this list. Unticked lines stay here, and declined links are never offered again.
"""


# ---------- pure helpers (unit-tested) ----------
def key_of(path, target):
    return "%s|%s" % (path, target)


def plan(rec, seen, thr, floor):
    """Split one note's proposals into (apply_now, queue) lists, dropping anything already seen.
    rec = {'vault': [(score, target)], 'zotero': [(score, title, url)]}. Returns two dicts shaped like rec."""
    hi = {"vault": [], "zotero": []}
    lo = {"vault": [], "zotero": []}
    for s, t in rec["vault"]:
        if s >= floor:
            (hi if s >= thr else lo)["vault"].append((s, t))
    for s, t, u in rec["zotero"]:
        if s >= floor:
            (hi if s >= thr else lo)["zotero"].append((s, t, u))
    return hi, lo


def parse_review(text):
    """-> (head_text, [(heading, [lines])]). Keeps only list lines under `## ` headings."""
    parts = re.split(r"(?m)^(?=## )", text)
    head = parts[0]
    sections = []
    for p in parts[1:]:
        lines = p.rstrip("\n").split("\n")
        sections.append((lines[0], [l for l in lines[1:] if l.startswith("- ")]))
    return head, sections


def update_review(text, additions, thr, floor):
    """Drop applied lines (and headings left empty), append `additions` {note_path: [line,...]} and return new text."""
    _head, sections = parse_review(text) if text else ("", [])
    order, by = [], {}
    for heading, lines in sections:
        keep = [l for l in lines if not l.startswith("- [x]") and not l.startswith("- [X]")]
        if keep:
            order.append(heading)
            by[heading] = keep
    for path, lines in additions.items():
        note = path[:-3] if path.endswith(".md") else path
        heading = "## [[%s]]" % note
        if heading not in by:
            order.append(heading)
            by[heading] = []
        for l in lines:
            if l not in by[heading]:
                by[heading].append(l)
    out = [REVIEW_HEAD.format(floor=floor, thr=thr)]
    for h in order:
        out.append(h + "\n")
        out.extend(sorted(by[h], key=lambda l: -float(re.match(r"- \[ \] (\d\.\d\d)", l).group(1)) if re.match(r"- \[ \] (\d\.\d\d)", l) else 0))
        out.append("")
    return "\n".join(out) + "\n"


def review_lines(path, lo):
    rows = [(s, "- [ ] %.2f [[%s]] <!--v|%s|%s-->" % (s, t, path, t)) for s, t in lo["vault"]]
    rows += [(s, "- [ ] %.2f Zotero: %s <!--z|%s|%s-->" % (s, t[:80], path, u)) for s, t, u in lo["zotero"]]
    return [l for _s, l in sorted(rows, key=lambda r: -r[0])]


def review_keys(text):
    return {key_of(p, k) for _kind, p, k in re.findall(r"<!--([vz])\|([^|]*)\|(.*?)-->", text or "")}


# ---------- state ----------
def load_state(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {"seen": [], "done": {}}


def save_state(path, st):
    tmp = path + ".tmp"
    json.dump(st, open(tmp, "w", encoding="utf-8"), indent=1)
    os.replace(tmp, path)


def seed(vault, state, proposals_path):
    props = ar.parse_proposals(open(proposals_path, encoding="utf-8").read())
    seen = set(state["seen"])
    for path, rec in props.items():
        state["done"][path] = "seeded"
        for _s, t in rec["vault"]:
            seen.add(key_of(path, t))
        for _s, _t, u in rec["zotero"]:
            seen.add(key_of(path, u))
    rp = os.path.join(vault, REVIEW_REL)
    if os.path.exists(rp):
        seen |= review_keys(open(rp, encoding="utf-8").read())
    state["seen"] = sorted(seen)
    return len(props), len(seen)


# ---------- Qdrant ----------
def collect_notes(c, qm, cutoff, done):
    notes = collections.defaultdict(lambda: {"vecs": [], "payload": None})
    offset = None
    while True:
        pts, offset = c.scroll("second_brain", limit=256, offset=offset, with_payload=True, with_vectors=True,
                               scroll_filter=qm.Filter(must=[qm.FieldCondition(key="source", match=qm.MatchAny(any=["linkedin", "bluesky", "email"]))]))
        for p in pts:
            path = p.payload.get("path", "")
            if path.startswith(SCOPE_DIRS) and path not in done and (p.payload.get("date") or "") >= cutoff:
                notes[path]["vecs"].append(p.vector)
                notes[path]["payload"] = notes[path]["payload"] or p.payload
        if offset is None:
            return notes


def propose(c, qm, path, d, floor):
    import related_links as rl
    q = rl.mean_vec(d["vecs"])
    res = c.query_points("second_brain", query=q, limit=60, with_payload=True,
                         query_filter=qm.Filter(must_not=[qm.FieldCondition(key="path", match=qm.MatchValue(value=path))]))
    best = {}
    for r in res.points:
        pp = r.payload["path"]
        if pp.startswith(EXCLUDE_PREFIXES) or any(x in pp for x in EXCLUDE_CONTAINS):
            continue
        if pp not in best or r.score > best[pp][0]:
            best[pp] = (r.score, r.payload)
    vault = [(s, rl.link_for(pl)[2:-2]) for s, pl in sorted(best.values(), key=lambda x: -x[0]) if s >= floor][:4]
    zr = c.query_points("zotero_library_v2", query=q, limit=12, with_payload=True)
    seenz, zot = set(), []
    for r in zr.points:
        k = r.payload.get("item_key") or r.payload.get("title")
        link = r.payload.get("zotero_link") or r.payload.get("link") or ""
        if k in seenz or r.score < floor or not link.startswith("zotero://"):
            continue
        seenz.add(k)
        zot.append((r.score, (r.payload.get("title") or "")[:90], link))
    return {"vault": vault, "zotero": zot[:2]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", default=VAULT)
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--since-days", type=int, default=21)
    ap.add_argument("--apply-at", type=float, default=0.75)
    ap.add_argument("--floor", type=float, default=0.66)
    ap.add_argument("--max-notes", type=int, default=60)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--seed-from")
    ap.add_argument("--backup")
    a = ap.parse_args()
    state_path = os.path.join(a.data, "state.json")
    backup = a.backup or os.path.join(a.data, "backup")
    state = load_state(state_path)
    if a.seed_from:
        n, k = seed(a.vault, state, a.seed_from)
        save_state(state_path, state)
        print("seeded: %d notes marked done, %d links marked seen" % (n, k))
        return 0
    rp = os.path.join(a.vault, REVIEW_REL)
    if not a.dry_run and os.path.exists(rp):
        d, n = ar.apply_ticked(a.vault, REVIEW_REL, backup)
        print("applied ticked review links: %d note(s), %d link(s)" % (d, n))
    from qdrant_client import QdrantClient
    from qdrant_client import models as qm
    c = QdrantClient(host=os.environ.get("QDRANT_HOST", "qdrant"), port=int(os.environ.get("QDRANT_PORT", "6333")), timeout=120)
    cutoff = (datetime.date.today() - datetime.timedelta(days=a.since_days)).isoformat()
    notes = collect_notes(c, qm, cutoff, state["done"])
    seen = set(state["seen"])
    additions, applied_total, queued_total, processed = {}, 0, 0, 0
    for path, d in sorted(notes.items(), key=lambda x: x[1]["payload"].get("date") or "", reverse=True)[: a.max_notes]:
        rec = propose(c, qm, path, d, a.floor)
        rec = {"vault": [(s, t) for s, t in rec["vault"] if key_of(path, t) not in seen],
               "zotero": [(s, t, u) for s, t, u in rec["zotero"] if key_of(path, u) not in seen]}
        hi, lo = plan(rec, seen, a.apply_at, a.floor)
        if a.dry_run:
            print("%s: apply %d, queue %d" % (path, len(hi["vault"]) + len(hi["zotero"]), len(lo["vault"]) + len(lo["zotero"])))
        else:
            if hi["vault"] or hi["zotero"]:
                _d, n = ar.apply(a.vault, {path: hi}, a.apply_at, backup)
                applied_total += n
            lines = review_lines(path, lo)
            if lines:
                additions[path] = lines
                queued_total += len(lines)
            for s, t in hi["vault"] + lo["vault"]:
                seen.add(key_of(path, t))
            for s, _t, u in hi["zotero"] + lo["zotero"]:
                seen.add(key_of(path, u))
            state["done"][path] = datetime.date.today().isoformat()
        processed += 1
    if not a.dry_run:
        old = open(rp, encoding="utf-8").read() if os.path.exists(rp) else ""
        new = update_review(old, additions, a.apply_at, a.floor)
        if new != old:
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            open(rp, "w", encoding="utf-8").write(new)
        state["seen"] = sorted(seen | review_keys(new))
        save_state(state_path, state)
    print("related-links job: %d new note(s) processed, %d link(s) applied, %d queued for review%s" %
          (processed, applied_total, queued_total, " (dry run)" if a.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
