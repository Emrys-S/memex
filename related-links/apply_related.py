#!/usr/bin/env python3
"""apply_related.py -- apply proposals from related_links.py to the vault, additively.

  python3 apply_related.py proposals.md --vault "/Users/emrys/Obsidian Vault" --apply 0.70 --review-note "Review/Related links to review.md"
  python3 apply_related.py --vault ... --apply-ticked "Review/Related links to review.md"

* `--apply T`: for every proposed link scoring >= T, add it to the capture note's frontmatter `related:` list
  (vault notes as quoted wikilinks) or `related_zotero:` list (Zotero items as "Title -- zotero://..."). Existing
  values are kept; duplicates are skipped; nothing else in the note is touched. Originals are copied to --backup first.
* `--review-note`: writes the proposals below T (down to the proposal floor) as a checkbox note, grouped by capture.
* `--apply-ticked`: applies the checked `- [x]` lines of that review note, then marks them applied.
Stdlib only, Python 3.8+.
"""
import argparse
import os
import re
import shutil
import sys
import unicodedata


def nfc(s):
    return unicodedata.normalize("NFC", s)


def parse_proposals(text):
    """-> {note_path: {'title':..., 'vault':[(score, target)], 'zotero':[(score, title, url)]}}"""
    out = {}
    for block in text.split("\n## ")[1:]:
        lines = block.split("\n")
        title = lines[0].strip()
        m = re.search(r"^`([^`]+)`", block, re.M)
        if not m:
            continue
        path = m.group(1)
        rec = {"title": title, "vault": [], "zotero": []}
        for l in lines:
            v = re.match(r"^- (\d\.\d\d)  \[\[([^\]]+)\]\]", l)
            z = re.match(r"^- (\d\.\d\d)  Zotero: (.*?)  (zotero://\S+)\s*$", l)
            if v:
                rec["vault"].append((float(v.group(1)), v.group(2)))
            elif z:
                rec["zotero"].append((float(z.group(1)), z.group(2).strip(), z.group(3)))
        out[path] = rec
    return out


def split_fm(text):
    m = re.match(r"(---[ \t]*\n)(.*?)(\n---[ \t]*(?:\n|$))", text, re.S)
    if not m:
        return None
    return m.group(1), m.group(2), m.group(3), text[m.end():]


def read_list(fm_lines, key):
    """Return (start, end, items) for a `key:` block, or None."""
    for i, l in enumerate(fm_lines):
        if re.match(r"^%s:[ \t]*(.*)$" % re.escape(key), l):
            rest = re.match(r"^%s:[ \t]*(.*)$" % re.escape(key), l).group(1).strip()
            j, items = i + 1, []
            if rest.startswith("["):
                items = [x.strip().strip("\"'") for x in rest.strip("[]").split(",") if x.strip()]
            elif rest:
                items = [rest.strip("\"'")]
            while j < len(fm_lines) and re.match(r"^\s+- ", fm_lines[j]):
                items.append(fm_lines[j].strip()[2:].strip().strip("\"'"))
                j += 1
            return i, j, items
    return None


def merge_field(text, key, new_items):
    """Add new_items to frontmatter list `key` (created before `status:`/end if absent). Returns (text, added)."""
    parts = split_fm(text)
    if not parts:
        return text, 0
    head, fm, tail, body = parts
    lines = fm.split("\n")
    found = read_list(lines, key)
    existing = found[2] if found else []
    have = {nfc(x) for x in existing}
    add = [x for x in new_items if nfc(x) not in have]
    if not add:
        return text, 0
    block = [key + ":"] + ["  - %s" % ('"%s"' % x.replace('"', "'")) for x in existing + add]
    if found:
        lines[found[0]:found[1]] = block
    else:
        idx = next((i for i, l in enumerate(lines) if l.startswith("status:")), len(lines))
        lines[idx:idx] = block
    return head + "\n".join(lines) + tail + body, len(add)


def find_note(vault, rel):
    p = os.path.join(vault, rel)
    if os.path.exists(p):
        return p
    d, b = os.path.dirname(p), os.path.basename(p)
    if os.path.isdir(d):
        for f in os.listdir(d):
            if nfc(f) == nfc(b):
                return os.path.join(d, f)
    return None


def apply(vault, props, thr, backup, only=None):
    done, links = 0, 0
    for path, rec in props.items():
        v = [t for s, t in sorted(rec["vault"], reverse=True) if s >= thr and (not only or (path, t) in only)]
        z = ["%s -- %s" % (t, u) for s, t, u in sorted(rec["zotero"], reverse=True) if s >= thr and (not only or (path, u) in only)]
        if not v and not z:
            continue
        p = find_note(vault, path)
        if not p:
            print("missing note: %s" % path, file=sys.stderr)
            continue
        text = open(p, encoding="utf-8").read()
        new = text
        a1 = a2 = 0
        if v:
            new, a1 = merge_field(new, "related", ["[[%s]]" % x for x in v])
        if z:
            new, a2 = merge_field(new, "related_zotero", z)
        if new != text:
            if backup:
                bp = os.path.join(backup, path)
                if not os.path.exists(bp):
                    os.makedirs(os.path.dirname(bp), exist_ok=True)
                    shutil.copy2(p, bp)
            open(p, "w", encoding="utf-8").write(new)
            done += 1
            links += a1 + a2
    return done, links


def demote(vault, props, thr, backup):
    """Remove previously applied links that the proposals score below `thr` (user-added links are untouched)."""
    done, removed = 0, 0
    for path, rec in props.items():
        low_v = {nfc("[[%s]]" % t) for s, t in rec["vault"] if s < thr}
        low_z = {nfc("%s -- %s" % (t, u)) for s, t, u in rec["zotero"] if s < thr}
        if not low_v and not low_z:
            continue
        p = find_note(vault, path)
        if not p:
            continue
        text = open(p, encoding="utf-8").read()
        parts = split_fm(text)
        if not parts:
            continue
        head, fm, tail, body = parts
        lines = fm.split("\n")
        for key, low in (("related_zotero", low_z), ("related", low_v)):
            found = read_list(lines, key)
            if not found:
                continue
            keep = [x for x in found[2] if nfc(x) not in low]
            if len(keep) == len(found[2]):
                continue
            removed += len(found[2]) - len(keep)
            block = [key + ":"] + ["  - \"%s\"" % x.replace('"', "'") for x in keep] if keep else [key + ":"]
            lines[found[0]:found[1]] = block
        new = head + "\n".join(lines) + tail + body
        if new != text:
            if backup:
                bp = os.path.join(backup, path)
                if not os.path.exists(bp):
                    os.makedirs(os.path.dirname(bp), exist_ok=True)
                    shutil.copy2(p, bp)
            open(p, "w", encoding="utf-8").write(new)
            done += 1
    return done, removed


def write_review(vault, props, floor, thr, rel):
    out = ["---", "type: review-queue", "tags:", "  - related-links", "---", "",
           "# Related links to review", "",
           "Proposed cross-links scoring %.2f to %.2f (below the auto-apply threshold of %.2f). Tick the ones you want, then run "
           "`python3 related-links/apply_related.py --vault ... --apply-ticked \"%s\"` on the Mac. Unticked lines are ignored." % (floor, thr, thr, rel), ""]
    n = 0
    for path, rec in props.items():
        rows = [("v", s, t, None) for s, t in rec["vault"] if floor <= s < thr] + [("z", s, t, u) for s, t, u in rec["zotero"] if floor <= s < thr]
        if not rows:
            continue
        note = path[:-3] if path.endswith(".md") else path
        out.append("## [[%s]]" % note)
        out.append("")
        for kind, s, t, u in sorted(rows, key=lambda r: -r[1]):
            n += 1
            if kind == "v":
                out.append("- [ ] %.2f [[%s]] <!--v|%s|%s-->" % (s, t, path, t))
            else:
                out.append("- [ ] %.2f Zotero: %s <!--z|%s|%s-->" % (s, t[:80], path, u))
        out.append("")
    p = os.path.join(vault, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write("\n".join(out) + "\n")
    return n


def apply_ticked(vault, rel, backup):
    p = os.path.join(vault, rel)
    text = open(p, encoding="utf-8").read()
    only, props = set(), {}
    for m in re.finditer(r"^- \[[xX]\] (\d\.\d\d) (.*?) <!--([vz])\|([^|]*)\|(.*?)-->", text, re.M):
        score, label, kind, path, key = float(m.group(1)), m.group(2), m.group(3), m.group(4), m.group(5)
        rec = props.setdefault(path, {"vault": [], "zotero": []})
        if kind == "v":
            rec["vault"].append((score, key)); only.add((path, key))
        else:
            title = re.sub(r"^Zotero:\s*", "", label)
            rec["zotero"].append((score, title, key)); only.add((path, key))
    done, links = apply(vault, props, 0.0, backup, only)
    text = re.sub(r"^- \[[xX]\] ", "- [x] (applied) ", text, flags=re.M)
    open(p, "w", encoding="utf-8").write(text)
    return done, links


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("proposals", nargs="?")
    ap.add_argument("--vault", required=True)
    ap.add_argument("--apply", type=float)
    ap.add_argument("--floor", type=float, default=0.66)
    ap.add_argument("--review-note")
    ap.add_argument("--apply-ticked")
    ap.add_argument("--demote-below", type=float, help="remove already-applied links scoring below this (raises the threshold)")
    ap.add_argument("--backup", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "backup"))
    a = ap.parse_args()
    if a.apply_ticked:
        d, n = apply_ticked(a.vault, a.apply_ticked, a.backup)
        print("applied ticked links: %d note(s) changed, %d link(s) added" % (d, n))
        return 0
    props = parse_proposals(open(a.proposals, encoding="utf-8").read())
    if a.demote_below is not None:
        d, n = demote(a.vault, props, a.demote_below, a.backup)
        print("demoted below %.2f: %d note(s) changed, %d link(s) removed" % (a.demote_below, d, n))
        if a.review_note and a.apply is None:
            a.apply = a.demote_below
    if a.apply is not None:
        d, n = apply(a.vault, props, a.apply, a.backup)
        print("applied >= %.2f: %d note(s) changed, %d link(s) added (originals in %s)" % (a.apply, d, n, a.backup))
    if a.review_note:
        thr = a.apply if a.apply is not None else 0.70
        print("review note: %d proposal(s) written to %s" % (write_review(a.vault, props, a.floor, thr, a.review_note), a.review_note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
