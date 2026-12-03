#!/usr/bin/env python3
"""Pick a spread of Boox page images already saved in the vault (the pipeline keeps a JPEG of every page it OCRs) and copy them
into ocr-eval/pages/. Spread = at most one page per note first, then more, so the sample isn't dominated by one long note.

  python3 pick_pages.py [N]      default 10; deterministic (seeded), re-running gives the same pages
"""
import json
import random
import shutil
import sys

from common import PAGES, VAULT

ASSETS = VAULT / "Inbox" / "Boox notes" / "assets"


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    by_note = {}
    for p in sorted(ASSETS.rglob("*-p[0-9]*.jpg")):
        by_note.setdefault(p.parent.name, []).append(p)
    rnd = random.Random(2026)
    notes = sorted(by_note)
    rnd.shuffle(notes)
    chosen = []
    rounds = 0
    while len(chosen) < n and rounds < 10:
        for note in notes:
            pool = [p for p in by_note[note] if p not in chosen]
            if pool and len(chosen) < n:
                chosen.append(rnd.choice(pool))
        rounds += 1
    PAGES.mkdir(exist_ok=True)
    out = []
    for i, p in enumerate(chosen, 1):
        pid = f"page{i:02d}"
        shutil.copyfile(p, PAGES / f"{pid}.jpg")
        out.append({"id": pid, "source": str(p.relative_to(VAULT)), "note": p.parent.name})
    (PAGES / "pages.json").write_text(json.dumps(out, indent=2))
    print(f"{len(by_note)} notes with page images; copied {len(out)} pages to {PAGES}")
    for o in out:
        print(f"  {o['id']}  {o['note']}")


if __name__ == "__main__":
    main()
