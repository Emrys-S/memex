"""
confirmation.py
---------------
Confirmation relay for the newsletter-watcher (added 2026-11-26). Subscribing a dedicated ingest address, or setting up
a Gmail forward, produces a confirmation email (a link to click, or a code). Such mail must NOT go the newsletter route:
that route fetches links (which can silently confirm, cancel or consume a sign-in link) and writes a searchable note.
Instead the code / link is sent to Telegram for the user to act on, and a private copy is kept under /data.

Nothing here ever requests a link taken from an email. Telegram link previews are disabled for the same reason: a
preview makes Telegram's servers open the URL.

detect() is deliberately conservative, because a false positive would divert a real newsletter: the message must be
short, look like a confirmation, and contain a code or a link.
"""
import hashlib
import html as htmllib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import newsletter_registry as nreg

MAX_WORDS_SUBJECT_MATCH = 450    # confirmation mails are short; newsletters run to thousands of words
MAX_WORDS_BODY_MATCH = 250
MAX_LINKS = 3
MAX_PER_HOUR = 20                # anyone can mail an ingest address: do not let that flood the chat
TELEGRAM_LIMIT = 4000

_PREFIX = re.compile(r"^\s*(?:(?:fwd?|fw|re|wg|tr|aw)\s*:\s*)+", re.I)
_SUBJECT = re.compile(
    r"\bplease\s+(?:confirm|verify)\b|"
    r"\bconfirm(?:ing)?\s+(?:your|my|this|the)\s+(?:\w+\s+){0,3}?(?:subscription|e-?mail|address|sign[- ]?up|registration|account)\b|"
    r"\bconfirm\s+your\s+subscription\b|\bsubscription\s+confirmation\b|\bconfirm\s+(?:subscription|sign[- ]?up)\b|"
    r"\b(?:verify|activate)\s+(?:your|my|this)\s+(?:\w+\s+){0,3}?(?:e-?mail|address|account|subscription|identity)\b|"
    r"\b(?:confirmation|verification|security|log[- ]?in|sign[- ]?in|one[- ]time)\s+(?:code|link)\b|"
    r"\bcomplete\s+your\s+(?:sign[- ]?up|subscription|registration)\b|"
    r"\bforwarding\s+confirmation\b|"
    r"\bconfirmation\s+(?:is\s+)?(?:required|needed)\b|"
    r"\b\d{4,8}\s+is\s+your\b|\bcode\s+(?:is\s+|:\s*)\d{4,8}\b|"
    r"\bfinish\s+(?:signing\s+in|subscribing|signing\s+up)\b|\bsign\s+in\s+to\s+\S+", re.I)
_BODY = re.compile(
    r"\b(?:please|click|tap)\b[^.!?\n]{0,90}?\b(?:confirm|verify|activate)\b[^.!?\n]{0,60}?"
    r"\b(?:subscription|subscribe|e-?mail|address|sign[- ]?up|account)\b|"
    r"\bplease\s+confirm\s+to\s+(?:get|receive|join)\b|\bclick\s+(?:here\s+)?to\s+confirm\b|"
    r"\byes,?\s+subscribe\s+me\b|\bconfirm\s+your\s+(?:subscription|e-?mail\s+address)\b", re.I)

_CODE_PATTERNS = (
    re.compile(r"(?:confirmation|verification|security|log[- ]?in|sign[- ]?in|one[- ]time)\s+code(?:\s+is)?\s*[:\-]?\s*(\d{4,10})\b", re.I),
    re.compile(r"\b(\d{4,8})\s+is\s+your\b", re.I),
    re.compile(r"\bcode(?:\s+is)?\s*[:\-]\s*(\d{4,10})\b", re.I),
    re.compile(r"\bcode\s+is\s+(\d{4,10})\b", re.I),
)
_LONE_CODE = re.compile(r"^\s*(\d{6,8})\s*$", re.M)

_ACTION = re.compile(r"confirm|verify|activate|subscribe me|sign[- ]?in|log[- ]?in|complete|finish|get started|accept|^yes\b", re.I)
_ACTION_URL = re.compile(r"confirm|verif|activat|magic|sign[-_]?in|log[-_]?in|/vf-|token=|opt[-_]?in", re.I)
_REFUSE = re.compile(r"cancel|unsubscri|didn.?t (?:sign|request)|did not (?:sign|request)|not you\b|privacy|terms|help cent|support", re.I)
_REFUSE_URL = re.compile(r"/uf-|unsubscri|/cancel|privacy|/terms|support\.google", re.I)

# Links that confirm a subscription when merely opened: the newsletter route must never fetch these, even in mail that
# detect() did not recognise.
_CONFIRM_URL = re.compile(r"/subscribe/confirm|/confirm(?:ation)?[-_/]?(?:subscription|email|e-mail|signup|sign-up|optin|opt-in)|/mail/[uv]f-", re.I)
_CONFIRM_ANCHOR = re.compile(
    r"^\W*(?:yes,?\s+)?(?:please\s+)?(?:confirm|verify|activate)\s+(?:my\s+|your\s+|this\s+|the\s+)?"
    r"(?:subscription|subscribe|e-?mail(?:\s+address)?|address|account|sign[- ]?up)\b|^\W*yes,?\s+subscribe\s+me\b", re.I)


def is_confirmation_link(url: str, anchor_text: str = "") -> bool:
    return bool(_CONFIRM_URL.search(url or "")) or bool(_CONFIRM_ANCHOR.search(anchor_text or ""))


_ANCHOR = re.compile(r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
_URL = re.compile(r"https?://[^\s<>\"'\)\]]+")
_TAG = re.compile(r"<[^>]+>")


def _text_of(plain: str, html: str) -> str:
    if plain and plain.strip():
        return plain
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", html or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", t)
    return htmllib.unescape(_TAG.sub(" ", t))


def _find_code(subject: str, text: str):
    for pattern in _CODE_PATTERNS:
        for source in (text, subject):
            m = pattern.search(source)
            if m:
                return m.group(1)
    if re.search(r"\bcode\b", subject + " " + text, re.I):
        m = _LONE_CODE.search(text)
        if m:
            return m.group(1)
    return None


def _find_links(html: str, text: str):
    """-> (action_links, other_links), each a list of (label, url). Cancel / unsubscribe links are never included."""
    candidates = []                                          # (url, label, context)
    for href, inner in _ANCHOR.findall(html or ""):
        label = re.sub(r"\s+", " ", htmllib.unescape(_TAG.sub(" ", inner))).strip()
        candidates.append((htmllib.unescape(href).strip(), label, ""))
    if not candidates:
        for m in _URL.finditer(text or ""):
            before = (text[max(0, m.start() - 220):m.start()]).split("\n\n")
            context = before[-1] if before[-1].strip() else (before[-2] if len(before) > 1 else "")
            context = _URL.sub(" ", context)
            candidates.append((m.group(0).rstrip(".,;:"), "", context))
    scored, others, seen = [], [], set()
    for url, label, context in candidates:
        if not url.lower().startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        if nreg.is_admin_link(url, label) or _REFUSE_URL.search(url) or _REFUSE.search(label):
            continue
        last_sentence = re.split(r"(?<=[.!?])\s+", context.strip())[-1] if context.strip() else ""
        if _REFUSE.search(last_sentence):
            continue
        score = (2 if _ACTION.search(label) else 0) + (1 if _ACTION_URL.search(url) else 0) + (1 if _ACTION.search(context) else 0)
        (scored if score else others).append((score, label, url))
    scored.sort(key=lambda x: -x[0])
    return [(l, u) for _, l, u in scored[:MAX_LINKS]], [(l, u) for _, l, u in others[:MAX_LINKS]]


def detect(subject: str, plain: str, html: str):
    """-> {'code': str|None, 'links': [(label, url)], 'guessed': bool} for a confirmation email, else None."""
    clean = _PREFIX.sub("", subject or "")
    text = _text_of(plain, html)
    words = len(_URL.sub(" ", text).split())
    by_subject = bool(_SUBJECT.search(clean)) and words <= MAX_WORDS_SUBJECT_MATCH
    by_body = bool(_BODY.search(re.sub(r"[ \t]+", " ", text))) and words <= MAX_WORDS_BODY_MATCH
    if not (by_subject or by_body):
        return None
    code = _find_code(clean, text)
    links, others = _find_links(html, text)
    guessed = False
    if not links and not code:
        links, guessed = others, bool(others)
    if not links and not code:
        return None
    return {"code": code, "links": links, "guessed": guessed}


def dkim_result(headers_json: str) -> str:
    try:
        for k, v in json.loads(headers_json or "[]"):
            if str(k).lower() == "x-mailgun-dkim-check-result":
                return str(v).strip().lower()
    except Exception:
        pass
    return "unknown"


def format_message(conf: dict, sender: str, recipient: str, subject: str, dkim: str) -> str:
    head = ["memex: a confirmation email arrived", f"From: {sender[:150]}", f"To: {recipient[:150]}",
            f"Subject: {subject[:200]}", f"Sender signature check (DKIM): {dkim}"]
    if conf.get("code"):
        head += ["", f"Code: {conf['code']}"]
    tail = ["", "Act only if you just signed up for this. Nothing has been opened. A link may sign you in."]
    body = []
    if conf.get("guessed"):
        body += ["", "I could not tell which link confirms; these are the links in the message."]
    room = TELEGRAM_LIMIT - len("\n".join(head + body + tail))
    omitted = 0
    for label, url in conf.get("links", []):
        block = ["", f"{label[:80] or 'Link'}  [{urlparse(url).netloc}]", url]
        size = len("\n".join(block)) + 1
        if size > room:                       # never send a cut-off link
            omitted += 1
            continue
        body += block
        room -= size
    if omitted:
        body += ["", f"{omitted} link(s) too long to send; see the copy saved on the NAS."]
    return "\n".join(head + body + tail)


def send_telegram(text: str, token: str, chat_id: str, post=None, tries: int = 3, pause: float = 5.0) -> bool:
    if not token or not chat_id:
        return False
    if post is None:
        import requests
        post = requests.post
    base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org")
    for attempt in range(tries):
        try:
            r = post(f"{base}/bot{token}/sendMessage", timeout=20, data={
                "chat_id": chat_id, "text": text,
                "disable_web_page_preview": "true", "link_preview_options": json.dumps({"is_disabled": True})})
            if r.json().get("ok"):
                return True
        except Exception:
            pass                              # never log the exception: its text can contain the bot token
        if attempt + 1 < tries:
            time.sleep(pause)
    return False


def handle(conf: dict, fields: dict, store_dir, token: str, chat_id: str, post=None, now=None) -> str:
    """Save a private copy, then relay. -> 'sent', 'send-failed' or 'rate-limited'."""
    now = now or time.time()
    store = Path(store_dir)
    store.mkdir(parents=True, exist_ok=True)
    sender = fields.get("from", fields.get("sender", ""))
    recipient = fields.get("recipient", "")
    subject = fields.get("subject", "(no subject)")
    recent = [p for p in store.glob("*.json") if now - p.stat().st_mtime < 3600]
    ident = hashlib.sha256((fields.get("Message-Id") or subject + sender + str(now)).encode()).hexdigest()[:12]
    path = store / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(now))}-{ident}.json"
    record = {"from": sender, "to": recipient, "subject": subject, "code": conf.get("code"), "links": conf.get("links"),
              "body_plain": fields.get("body-plain", ""), "status": "pending"}

    def save():
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(record, f, indent=2, ensure_ascii=False)

    save()
    if len(recent) >= MAX_PER_HOUR:
        record["status"] = "rate-limited"
    else:
        message = format_message(conf, sender, recipient, subject, dkim_result(fields.get("message-headers", "")))
        record["status"] = "sent" if send_telegram(message, token, chat_id, post=post) else "send-failed"
    save()
    return record["status"]
