#!/usr/bin/env python3
"""backfill_type.py -- add the missing `type:` line to legacy notes whose pipeline predates the schema.

For every schema type flagged `legacy_missing_type` (boox-note, newsletter), finds notes in the type's folders that have
frontmatter but no `type`, and inserts `type: <name>` right after the `source:` line (else after `title:`, else first).
Nothing else in the note changes. Notes with no frontmatter at all are left alone (memex_lint reports those as E001).
The original of every edited note is copied to --backup first.

  python3 backfill_type.py --vault "/Users/emrys/Obsidian Vault" --dry-run
  python3 backfill_type.py --vault "/Users/emrys/Obsidian Vault"
"""
import argparse
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def add_type(text, tname):
    """Return text with `type: tname` added to the frontmatter, or None when there is nothing to do."""
    m = re.match(r"(---[ \t]*\n)(.*?)(\n---[ \t]*(?:\n|$))", text, re.S)
    if not m:
        return None
    head, fm, tail = m.group(1), m.group(2), m.group(3)
    lines = fm.split("\n")
    if any(re.match(r"^type:[ \t]*\S", l) for l in lines):
        return None
    lines = [l for l in lines if not re.match(r"^type:[ \t]*$", l)]          # drop an empty `type:` placeholder
    idx = next((i + 1 for i, l in enumerate(lines) if l.startswith("source:")), None)
    if idx is None:
        idx = next((i + 1 for i, l in enumerate(lines) if l.startswith("title:")), 0)
    lines.insert(idx, "type: %s" % tname)
    return head + "\n".join(lines) + tail + text[m.end():]


def targets(vault, schema):
    for tname, spec in schema["types"].items():
        if not spec.get("legacy_missing_type"):
            continue
        for folder in spec.get("folders", []):
            base = os.path.join(vault, folder)
            if not os.path.isdir(base):
                continue
            for dp, dn, fn in os.walk(base):
                dn[:] = [d for d in dn if not d.startswith(".")]
                if not spec.get("recursive") and dp != base:
                    continue
                for f in fn:
                    if f.endswith(".md"):
                        yield tname, os.path.join(dp, f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", required=True)
    ap.add_argument("--schema", default=os.path.join(HERE, "schema.json"))
    ap.add_argument("--backup", default=os.path.join(HERE, "backup-type"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    schema = json.load(open(a.schema, encoding="utf-8"))
    changed, skipped_nofm, counts = 0, 0, {}
    for tname, p in targets(a.vault, schema):
        text = open(p, encoding="utf-8").read()
        if not text.startswith("---"):
            skipped_nofm += 1
            continue
        new = add_type(text, tname)
        if new is None:
            continue
        counts[tname] = counts.get(tname, 0) + 1
        if not a.dry_run:
            rel = os.path.relpath(p, a.vault)
            bp = os.path.join(a.backup, rel)
            os.makedirs(os.path.dirname(bp), exist_ok=True)
            if not os.path.exists(bp):
                shutil.copy2(p, bp)
            open(p, "w", encoding="utf-8").write(new)
        changed += 1
    print("%s %d note(s) %s; %d without frontmatter left alone" % ("would add type to" if a.dry_run else "added type to", changed, counts, skipped_nofm))
    return 0


if __name__ == "__main__":
    sys.exit(main())
