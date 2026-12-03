"""capture_dispatch.py -- which inbound addresses are capture addresses, and how the newsletter watcher hands them over.

Stdlib + requests. Copied into BOTH build contexts (newsletter-watcher and email-capture), so keep it tiny.

Capture addresses are reserved local-parts of the ingest domain: inbox@, read@, zotero@, note@ (optionally with a
+tag, e.g. zotero+agentic-ai-governance@). Every other address at the domain stays a newsletter address.
"""
import re

RESERVED = ("inbox", "read", "zotero", "note")


def addr_of(header: str) -> str:
    """'Name <a@b.c>' or 'a@b.c' -> 'a@b.c' (lower-cased)."""
    m = re.search(r"<([^>]+)>", header or "")
    return (m.group(1) if m else (header or "")).strip().lower()


def parse_recipient(recipient: str, domain: str):
    """-> (prefix, tag) for a capture address at `domain`, else None. `recipient` may hold several addresses."""
    for part in (recipient or "").split(","):
        local, _, dom = addr_of(part).partition("@")
        if dom != (domain or "").lower():
            continue
        prefix, _, tag = local.partition("+")
        if prefix in RESERVED:
            return prefix, tag
    return None


def is_capture_recipient(recipient: str, domain: str) -> bool:
    return parse_recipient(recipient, domain) is not None


def forward(raw: bytes, content_type: str, url: str, timeout: int = 10) -> bool:
    """Pass the original Mailgun POST (already signature-checked) to the capture service. True if it accepted it."""
    import requests
    try:
        r = requests.post(url, data=raw, headers={"Content-Type": content_type}, timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False
