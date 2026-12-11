"""Idempotent Boox page imports: decide, for each exported page, which vault note it belongs to.

The importer used to derive a note's file name from the notebook title plus whatever naming scheme was current
(`2026-07-01-Title.md`, `Title.md`, `Work-Title.md`, ...), and it kept no record of which pages it had imported.
When the scheme changed, every page was imported again as a new file. This module fixes that:

* Every imported page is recorded in a JSON ledger under stable keys: the Boox notebook ID plus page number, the
  SHA-256 of the page image, and a fingerprint of its normalised transcription. Any one of them finding a match
  means "already imported": the existing note is updated, wherever it lives and whatever it is called.
* Notes written before the ledger existed are *adopted*: a page with no ledger entry is matched to an existing note
  whose title is the same once date and Work-/Personal- prefixes are stripped and whose text is a close match
  (re-running OCR changes a few words, so the comparison is fuzzy).
* Pages whose transcription is empty, blank, or only "test"/"test N" are skipped.

Stdlib only, so the boox-watcher image needs no new dependency. Call `plan_page()` where the importer chooses an
output path, write the note to `plan.path` (unless `plan.action == "skip"`), then call `Ledger.record()` and
`Ledger.save()`. See README.md, "Duplicate-free imports".
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

LEDGER_VERSION = 1
ADOPT_SIMILARITY = 0.85        # close enough to call two OCR runs of one page the same page
DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}[-_ ]+")
SCOPE_PREFIX = re.compile(r"^(?:work|personal)[-_ ]+", re.I)
TEST_ONLY = re.compile(r"^test(?:\s*\d+)?$", re.I)
BLANK_PHRASES = re.compile(       # whole replies (brackets and end punctuation removed) meaning "nothing here"
    r"(?:this\s+|the\s+)?(?:page|image)?\s*(?:is\s+|appears\s+(?:to\s+be\s+)?)?(?:completely\s+|entirely\s+)?"
    r"(?:blank|empty)(?:\s+page)?"
    r"|(?:there\s+is\s+)?no\s+(?:handwritten\s+|legible\s+)?(?:text|handwriting|writing)"
    r"(?:\s+(?:found|visible|is\s+visible))?(?:\s+(?:on|in)\s+(?:this|the)\s+(?:page|image))?",
    re.I,
)
EMBED = re.compile(r"!\[\[[^\]]*\]\]")
FRONTMATTER = re.compile(r"\A---\n.*?\n---\n?", re.S)


# ---------------------------------------------------------------- names and text

def canonical_title(name: str) -> str:
    """'2026-07-01-Work-Some Page.md' -> 'some page': the part of a note name every naming scheme shared."""
    stem = Path(name).name
    if stem.lower().endswith(".md"):
        stem = stem[:-3]
    prev = None
    while prev != stem:                       # prefixes came in either order across schemes
        prev = stem
        stem = DATE_PREFIX.sub("", stem)
        stem = SCOPE_PREFIX.sub("", stem)
    return re.sub(r"\s+", " ", stem).strip().casefold()


def strip_note_chrome(text: str, title: str = "") -> str:
    """Remove what the importer adds around a transcription: frontmatter, image embeds, the callout wrapper,
    and headings that only repeat the note title."""
    text = FRONTMATTER.sub("", text)
    out = []
    want = canonical_title(title) if title else None
    for line in text.splitlines():
        s = line.strip()
        if EMBED.search(s):
            continue
        if re.match(r"^>\s*\[!note\]", s, re.I):
            continue
        if want is not None:
            h = re.match(r"^#{1,6}\s+(.*)$", s)
            if h and canonical_title(h.group(1)) == want:
                continue
        out.append(line)
    return "\n".join(out)


def normalise(text: str) -> str:
    """Lower-case words only: markdown, punctuation and spacing differ between OCR runs and do not matter here."""
    text = EMBED.sub(" ", text)
    words = re.findall(r"[^\W_]+", text.casefold())
    return " ".join(words)


def text_fingerprint(text: str, title: str = "") -> str:
    return hashlib.sha256(normalise(strip_note_chrome(text, title)).encode()).hexdigest()


def similarity(a: str, b: str) -> float:
    a, b = normalise(a), normalise(b)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a.split(), b.split(), autojunk=False).ratio()


def is_trivial_transcription(text: Optional[str], title: str = "") -> bool:
    """True for a page not worth a note: empty, blank, a 'this page is blank' reply, or only 'test' / 'test 2'."""
    if text is None:
        return True
    body = strip_note_chrome(text, title)
    lines = []
    for line in body.splitlines():
        s = re.sub(r"^[#>\-*+\s]+", "", line).strip()     # headings, quotes, bullets
        s = s.strip("*_`~ ")
        if not s or re.fullmatch(r"[-_=*~.\s]+", s):          # empty or a rule
            continue
        lines.append(s)
    if not lines:
        return True
    joined = re.sub(r"^[\[(\s]+|[\])\s.!]+$", "", " ".join(lines))
    if BLANK_PHRASES.fullmatch(joined):
        return True
    return all(TEST_ONLY.match(l.rstrip(".!")) for l in lines)


def image_sha256(path: os.PathLike | str | None) -> Optional[str]:
    if not path or not Path(path).is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def page_key(notebook_id: Optional[str], page_no: Optional[int]) -> Optional[str]:
    if not notebook_id or page_no is None:
        return None
    return f"{notebook_id}#p{int(page_no)}"


# ---------------------------------------------------------------- ledger

class Ledger:
    """JSON record of imported pages. Each entry: note (vault-relative path), page_key, image, text, title."""

    def __init__(self, path: os.PathLike | str):
        self.path = Path(path)
        self.entries: list[dict] = []
        if self.path.exists():
            data = json.loads(self.path.read_text() or "{}")
            self.entries = list(data.get("pages", []))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump({"version": LEDGER_VERSION, "pages": self.entries}, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)            # atomic: a crash mid-write never leaves a half ledger

    def find(self, key: Optional[str] = None, image: Optional[str] = None,
             text: Optional[str] = None) -> Optional[dict]:
        for field, value in (("page_key", key), ("image", image), ("text", text)):
            if not value:
                continue
            for e in self.entries:
                if e.get(field) == value:
                    return e
        return None

    def notes(self) -> set[str]:
        return {e["note"] for e in self.entries if e.get("note")}

    def record(self, note: str, *, key: Optional[str] = None, image: Optional[str] = None,
               text: Optional[str] = None, title: str = "") -> dict:
        """Add or refresh the entry for this page. Matching on any key merges, so a renamed notebook (new page
        key, same image) or a re-rendered image (same key, new hash) updates one entry instead of adding one."""
        e = self.find(key, image, text)
        if e is None:
            e = {}
            self.entries.append(e)
        e["note"] = note
        for field, value in (("page_key", key), ("image", image), ("text", text)):
            if value:
                e[field] = value
        if title:
            e["title"] = title
        return e


# ---------------------------------------------------------------- planning one page

@dataclass
class Plan:
    action: str                 # "update" (ledger hit), "adopt" (legacy note matched), "create", or "skip"
    path: Optional[Path]        # absolute path of the note to write; None when skipped
    reason: str = ""


def iter_inbox_notes(inbox: Path) -> Iterable[Path]:
    for p in sorted(inbox.rglob("*.md")):
        if "assets" in p.relative_to(inbox).parts:
            continue
        yield p


def plan_page(ledger: Ledger, vault_root: os.PathLike | str, proposed: os.PathLike | str, *,
              title: str, transcription: str, notebook_id: Optional[str] = None,
              page_no: Optional[int] = None, image_path: os.PathLike | str | None = None,
              inbox: os.PathLike | str | None = None) -> Plan:
    """Decide where this page goes. `proposed` is the path the importer's current naming scheme would use.

    Order: skip trivial pages; a ledger match on page key, image hash or text fingerprint -> update that note
    (if it still exists); a legacy note with the same canonical title and similar text -> adopt it; if the
    proposed file already exists -> update it; otherwise create it."""
    vault = Path(vault_root)
    proposed = Path(proposed)
    if not proposed.is_absolute():
        proposed = vault / proposed
    if is_trivial_transcription(transcription, title):
        return Plan("skip", None, "transcription is empty, blank or test-only")

    key = page_key(notebook_id, page_no)
    img = image_sha256(image_path)
    fp = text_fingerprint(transcription, title)
    hit = ledger.find(key, img, fp)
    if hit and (vault / hit["note"]).exists():
        return Plan("update", vault / hit["note"], "already imported")

    search = Path(inbox) if inbox else proposed.parent
    want = canonical_title(title or proposed.name)
    body = strip_note_chrome(transcription, title)
    best, best_score = None, 0.0
    if search.is_dir():
        for note in iter_inbox_notes(search):
            if canonical_title(note.name) != want:
                continue
            existing = strip_note_chrome(note.read_text(errors="replace"), note.stem)
            score = 1.0 if normalise(existing) == normalise(body) else similarity(existing, body)
            # a multi-page note holds this page among others: check containment too
            if score < ADOPT_SIMILARITY and normalise(body) and normalise(body) in normalise(existing):
                score = 1.0
            if score > best_score:
                best, best_score = note, score
    if best is not None and best_score >= ADOPT_SIMILARITY:
        return Plan("adopt", best, f"matches earlier import ({best_score:.2f})")

    if proposed.exists():
        return Plan("update", proposed, "proposed file already exists")
    return Plan("create", proposed, "new page")


def remember(ledger: Ledger, vault_root: os.PathLike | str, plan: Plan, *, title: str, transcription: str,
             notebook_id: Optional[str] = None, page_no: Optional[int] = None,
             image_path: os.PathLike | str | None = None) -> None:
    """Record a written page in the ledger (call after writing the note, then `ledger.save()`)."""
    if plan.action == "skip" or plan.path is None:
        return
    rel = Path(plan.path).resolve().relative_to(Path(vault_root).resolve()).as_posix()
    ledger.record(rel, key=page_key(notebook_id, page_no), image=image_sha256(image_path),
                  text=text_fingerprint(transcription, title), title=title)
