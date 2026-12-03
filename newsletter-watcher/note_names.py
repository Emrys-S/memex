"""Pick a filename for a newsletter note without silently dropping a different email.

Notes are named "<date> <subject>.md". Two different emails can share both (a welcome message from two
publications, a recurring subject), so "the file exists" is not enough to call something a repeat. A message is a
repeat only if the existing note carries the same message id, or (for redeliveries under a new id, and notes written
before ids were recorded) comes from the same sender with the same body. Anything else gets " (2)", " (3)", ...
"""
from pathlib import Path

MAX_COPIES = 50


def clean_id(message_id: str) -> str:
    """A message id made safe for a quoted one-line frontmatter value."""
    return " ".join(str(message_id or "").replace('"', "'").split())[:300]


def is_same_email(existing: str, message_id: str, sender: str, body: str) -> bool:
    mid = clean_id(message_id)
    head = existing.split("\n---", 1)[0]
    if mid and f'\nmessage_id: "{mid}"' in head:
        return True
    return f'\nsender: "{sender}"' in head and bool(body.strip()) and f"## Content\n\n{body}" in existing


def resolve(output_dir: Path, stem: str, message_id: str, sender: str, body: str) -> tuple[str, Path, bool]:
    """Return (stem, path, duplicate). duplicate=True means this email is already saved at path."""
    for n in range(1, MAX_COPIES + 1):
        s = stem if n == 1 else f"{stem} ({n})"
        path = Path(output_dir) / f"{s}.md"
        if not path.exists():
            return s, path, False
        if is_same_email(path.read_text(errors="replace"), message_id, sender, body):
            return s, path, True
    raise RuntimeError(f"more than {MAX_COPIES} notes named {stem!r}")
