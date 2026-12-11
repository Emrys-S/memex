#!/usr/bin/env python3
"""DRY RUN: list duplicate Boox notes and test-only notes in the vault's Boox inbox. Changes nothing.

Groups notes that hold the same handwritten page:
  * same title once date and Work-/Personal- prefixes are stripped, and similar text (OCR re-runs differ a little);
  * or identical text under different titles (e.g. one notebook exported under two names).
For each group it names the copy it would keep: one that embeds the handwritten image, then the newest
(frontmatter date + time, then file modification time). It also lists notes whose transcription is empty, blank
or only "test"/"test N".

Usage:
  python3 find_duplicates.py "/path/to/vault/Inbox/Boox notes"           # readable report
  python3 find_duplicates.py "/path/to/vault/Inbox/Boox notes" --json    # machine-readable
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import page_ledger as pl  # noqa: E402

EMBED_JPG = re.compile(r"!\[\[[^\]]+\.(?:jpe?g|png|webp)\]\]", re.I)


def frontmatter(text: str) -> dict:
    m = pl.FRONTMATTER.match(text)
    out = {}
    if m:
        for line in m.group(0).splitlines():
            kv = re.match(r"^(\w+):\s*\"?(.*?)\"?\s*$", line)
            if kv:
                out[kv.group(1)] = kv.group(2)
    return out


def load(inbox: Path) -> list[dict]:
    notes = []
    for p in pl.iter_inbox_notes(inbox):
        text = p.read_text(errors="replace")
        fm = frontmatter(text)
        title = fm.get("title") or p.stem
        body = pl.strip_note_chrome(text, title)
        notes.append({
            "path": p, "rel": p.relative_to(inbox).as_posix(), "title": title,
            "canon": pl.canonical_title(p.name), "body": body, "norm": pl.normalise(body),
            "has_image": bool(EMBED_JPG.search(text)),
            "sort": (fm.get("date", ""), fm.get("time", ""), p.stat().st_mtime),
            "trivial": pl.is_trivial_transcription(text, title),
        })
    return notes


def group(notes: list[dict], threshold: float = pl.ADOPT_SIMILARITY) -> list[list[dict]]:
    parent = list(range(len(notes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    live = [i for i, n in enumerate(notes) if not n["trivial"]]
    for a in range(len(live)):
        for b in range(a + 1, len(live)):
            i, j = live[a], live[b]
            ni, nj = notes[i], notes[j]
            if ni["norm"] and ni["norm"] == nj["norm"]:
                union(i, j)
            elif ni["canon"] == nj["canon"] and pl.similarity(ni["body"], nj["body"]) >= threshold:
                union(i, j)
    groups = {}
    for i in live:
        groups.setdefault(find(i), []).append(notes[i])
    return [g for g in groups.values() if len(g) > 1]


def keeper(g: list[dict]) -> dict:
    return max(g, key=lambda n: (n["has_image"], n["sort"]))


def report(inbox: Path) -> dict:
    notes = load(inbox)
    out = {"inbox": str(inbox), "notes_scanned": len(notes), "duplicate_groups": [], "test_or_blank": []}
    for g in sorted(group(notes), key=lambda g: keeper(g)["rel"].casefold()):
        k = keeper(g)
        out["duplicate_groups"].append({
            "keep": k["rel"],
            "would_remove": sorted(n["rel"] for n in g if n is not k),
            "keep_has_image": k["has_image"],
        })
    out["test_or_blank"] = sorted(n["rel"] for n in notes if n["trivial"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inbox", type=Path, help="the vault's 'Inbox/Boox notes' folder")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a report")
    a = ap.parse_args(argv)
    if not a.inbox.is_dir():
        ap.error(f"not a folder: {a.inbox}")
    r = report(a.inbox)
    if a.json:
        print(json.dumps(r, indent=1, ensure_ascii=False))
        return 0
    print(f"DRY RUN: nothing is moved or deleted. Scanned {r['notes_scanned']} notes in {r['inbox']}\n")
    print(f"{len(r['duplicate_groups'])} duplicate group(s):")
    for g in r["duplicate_groups"]:
        print(f"\n  keep   {g['keep']}" + ("" if g["keep_has_image"] else "   (no copy embeds the image)"))
        for rel in g["would_remove"]:
            print(f"  remove {rel}")
    print(f"\n{len(r['test_or_blank'])} test-only or blank note(s):")
    for rel in r["test_or_blank"]:
        print(f"  {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
