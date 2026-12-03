#!/usr/bin/env python3
"""
capture_watcher.py -- email capture for the second brain.

Mail to inbox@ / read@ / zotero@ / note@ (+tag) at the ingest domain reaches this service from the newsletter
watcher, which hands over the original, signature-checked Mailgun POST (see capture_dispatch.py). Anything else at
the domain remains a newsletter address and is not handled here.

  inbox@   a message: saved as a note in Inbox/Email. Up to 3 links become their own notes; a message with more is
           treated like a newsletter issue: ONE note, with each link as its own `## ` section so it is still
           searchable item by item (the indexer splits on `## `) without a note per link.
  read@    links to read later: one note per link (Resources/Email/Reading List), summarised.
  zotero@  links to papers/reports or attached PDFs: added to Zotero (zotero+<collection>@ or [Collection] in the
           subject picks the collection).
  note@    your own words, verbatim.

Attachments are stored (Resources/Email/Documents/files) with a note holding their extracted text, so the search
index finds them. Linked documents (PDF etc.) get the same treatment.

Only the allowlisted senders may use these addresses, and the message must pass DKIM aligned with its From domain.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from anthropic import Anthropic

import capture_core as cc
from capture_dispatch import parse_recipient
import zotero_core as zc

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("email-capture")

INGEST_DOMAIN = os.environ.get("INGEST_DOMAIN", "ingest.schoemaker.io")
ALLOWED = [a for a in os.environ.get("CAPTURE_ALLOWED_SENDERS", "").split(",") if a.strip()]
REQUIRE_DKIM = os.environ.get("REQUIRE_DKIM", "true").lower() != "false"
SIGNING_KEY = os.environ.get("MAILGUN_WEBHOOK_SIGNING_KEY", "")
MODEL = os.environ.get("CAPTURE_MODEL", "claude-haiku-4-5")
PORT = int(os.environ.get("CAPTURE_PORT", "8092"))
VAULT = Path(os.environ.get("VAULT_DIR", "/vault"))
INBOX_DIR = VAULT / "Inbox" / "Email"
RES_DIR = VAULT / "Resources" / "Email"
READING_DIR, DOCS_DIR = RES_DIR / "Reading List", RES_DIR / "Documents"
FILES_DIR = DOCS_DIR / "files"
STATE_FILE = Path(os.environ.get("STATE_FILE", "/data/state.json"))
TELEGRAM_TOKEN, TELEGRAM_CHAT = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")

SEPARATE_MAX = 3        # inbox@: up to this many links become their own notes; more -> one digest-style note
MAX_LINKS = {"inbox": 40, "read": 10, "zotero": 10}  # distinct articles processed; candidates are capped at 80
MAX_HTML, MAX_DOC = 6 * 1024 * 1024, 50 * 1024 * 1024
UA = {"User-Agent": "Mozilla/5.0 (compatible; second-brain-email-capture/1.0)"}

client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"]) if os.environ.get("ANTHROPIC_API_KEY") else None
state_lock = threading.Lock()
claims_lock, claimed = threading.Lock(), set()  # URLs being captured right now by some message (no duplicate notes)
work_slots = threading.Semaphore(2)  # the NAS is small; two messages at a time
_index = {"at": 0.0, "map": {}}


# ---------------------------------------------------------------- state, notifications
def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {"processed": [], "last_reject_notice": 0}


def save_state(s: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    s["processed"] = s["processed"][-2000:]
    STATE_FILE.write_text(json.dumps(s))


def notify(text: str) -> None:
    if not (TELEGRAM_TOKEN and TELEGRAM_CHAT):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", timeout=10,
                      json={"chat_id": TELEGRAM_CHAT, "text": text[:3900], "disable_web_page_preview": True})
    except Exception as e:
        log.warning("Telegram notice failed: %s", e)


# ---------------------------------------------------------------- LLM helpers (all best effort)
def llm(prompt: str, max_tokens: int = 700) -> str:
    if client is None:
        return ""
    try:
        r = client.messages.create(model=MODEL, max_tokens=max_tokens, messages=[{"role": "user", "content": prompt}])
        return r.content[0].text.strip()
    except Exception as e:
        log.warning("LLM call failed: %s", e)
        return ""


def llm_json(prompt: str, max_tokens: int = 700) -> dict:
    out = llm(prompt, max_tokens)
    m = re.search(r"\{.*\}", out, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except Exception:
        return {"_raw": out}


MIN_SUMMARY_CHARS = 400


def summarise(title: str, text: str) -> dict:
    """Title/summary/tags for a page or document. Very short text gets none: given a 40-character file the model
    will happily invent a plausible summary of what such a file 'probably' contains (seen in the 2026-11-03 live test)."""
    if len((text or "").strip()) < MIN_SUMMARY_CHARS:
        return {}
    j = llm_json(
        "Summarise this for a personal reading-list note, using only what the text below actually says. Reply with JSON only: "
        '{"title": "<a clear title if the given one is poor, else the same>", '
        '"summary": "<two short paragraphs in your own words, substantive enough to be useful without re-reading '
        'the original; never a verbatim reproduction>", "tags": ["<3-6 lowercase-kebab-case topic tags>"]}\n\n'
        f"Title: {title}\n\n{text[:12000]}")
    if "_raw" in j:
        j = {"summary": j["_raw"]}
    j["tags"] = [re.sub(r"[^a-z0-9-]", "", str(t).lower().replace(" ", "-")) for t in j.get("tags", [])][:6]
    return j


def one_line(subject: str, body: str) -> str:
    out = llm(f"One-sentence summary of this email, for a personal inbox note. Reply with ONLY the sentence, no heading "
              f"or label. Subject: {subject}.\n\n{body[:6000]}", 100)
    return re.sub(r"^\W*summary[^:\n]*:\W*", "", out, flags=re.I).strip()


# ---------------------------------------------------------------- fetching
class FetchError(Exception):
    pass


def fetch(url: str, limit: int = MAX_DOC) -> dict:
    """GET with the same SSRF guard as the Zotero tool: http(s) only, no private/internal addresses, every redirect
    re-checked, size capped."""
    cur = url
    for _ in range(5):
        try:
            zc.check_url(cur)
        except zc.ZoteroError as e:
            raise FetchError(str(e))
        r = requests.get(cur, headers=UA, timeout=25, stream=True, allow_redirects=False)
        try:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                cur = urljoin(cur, r.headers["Location"])
                continue
            r.raise_for_status()
            buf = bytearray()
            for chunk in r.iter_content(65536):
                buf += chunk
                if len(buf) > limit:
                    raise FetchError("too large")
            return {"url": cur, "ctype": r.headers.get("Content-Type", "").split(";")[0].strip().lower(),
                    "data": bytes(buf), "encoding": r.encoding}
        except requests.RequestException as e:
            raise FetchError(str(e))
        finally:
            r.close()
    raise FetchError("too many redirects")


def classify(f: dict) -> str:
    ext = urlsplit(f["url"]).path.lower().rsplit(".", 1)[-1] if "." in urlsplit(f["url"]).path else ""
    if f["data"][:4] == b"%PDF":
        return "pdf"
    if ext in ("docx", "epub") or f["ctype"] in ("application/epub+zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"):
        return ext or "docx"
    if "html" in f["ctype"] or b"<html" in f["data"][:2000].lower():
        return "html"
    return "other"


# ---------------------------------------------------------------- vault
def vault_index() -> dict:
    """normalised URL -> vault path (no .md) of every note that already records that link."""
    if time.time() - _index["at"] < 300 and _index["map"]:
        return _index["map"]
    m = {}
    pat = re.compile(r'^(?:link|url|post_url|external_link):\s*"?(https?://[^"\s]+)', re.M)
    for p in (VAULT / "Resources").rglob("*.md"):
        try:
            head = "\n".join(p.read_text(errors="ignore").splitlines()[:40])
        except OSError:
            continue
        for u in pat.findall(head):
            m.setdefault(cc.normalise_url(u), str(p.relative_to(VAULT).with_suffix("")))
    _index.update(at=time.time(), map=m)
    return m


def write_new(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return False
    path.write_text(content)
    return True


def unique_path(directory: Path, stem: str, key: str) -> Path:
    p = directory / f"{cc.safe_stem(stem)}.md"
    if p.exists() and key not in p.read_text(errors="ignore")[:2000]:
        p = directory / f"{cc.safe_stem(stem, 70)} ({hashlib.sha1(key.encode()).hexdigest()[:6]}).md"
    return p


def rel(p: Path) -> str:
    return str(p.relative_to(VAULT).with_suffix(""))


# ---------------------------------------------------------------- one link / one document
def store_document(name: str, data: bytes, source: str, date_str: str, via: str, anchor: str = "") -> dict:
    """Save the file, write a note with its extracted text. Returns {note, title, summary, error}."""
    fname = cc.safe_filename(name)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    stored = FILES_DIR / f"{date_str}-{fname}"
    if not stored.exists():
        stored.write_bytes(data)
    text, note = cc.extract_text(fname, data)
    j = summarise(anchor or fname, text) if text else {}
    title = (j.get("title") or anchor or fname.rsplit(".", 1)[0]).strip()
    path = unique_path(DOCS_DIR, title, str(stored.name))
    write_new(path, cc.render_document_note(title, source, str(stored.relative_to(VAULT)),
                                            j.get("summary", ""), text, note, date_str, via, j.get("tags", [])))
    return {"kind": "document", "note": rel(path), "title": title, "summary": j.get("summary", ""), "error": note}


def claim(keys) -> bool:
    with claims_lock:
        if any(k in claimed for k in keys):
            return False
        claimed.update(keys)
        return True


def release(keys) -> None:
    with claims_lock:
        claimed.difference_update(keys)


def process_link(link: dict, date_str: str, via: str, separate: bool, user_note: str = "", seen=None) -> dict:
    """-> {kind: article|document|existing|duplicate|failed, url, title, summary, note, error}. Writes a note only if
    `separate`. `seen` (a set) collects resolved URLs within one message: a newsletter links the same article twice (table
    of contents and 'Read more') under different tracking URLs, and only the first is processed."""
    url = link["url"]
    anchor = cc.useful_anchor(link["anchor"])
    hit = vault_index().get(cc.normalise_url(url))
    if hit:
        return {"kind": "existing", "url": url, "title": anchor or url, "note": hit, "summary": ""}
    keys = {cc.normalise_url(url)}
    if not claim(keys):  # another message is capturing this very link at this moment
        return {"kind": "existing", "url": url, "title": anchor or url, "note": "", "summary": ""}
    try:
        return _process_link(link, anchor, url, date_str, via, separate, user_note, seen, keys)
    finally:
        release(keys)


def _process_link(link, anchor, url, date_str, via, separate, user_note, seen, keys) -> dict:
    try:
        f = fetch(url)
    except FetchError as e:
        res = {"kind": "failed", "url": url, "title": anchor or cc.title_from_url(url), "summary": "",
               "error": f"fetch failed: {e}", "note": ""}
        final_url = url
    else:
        final_url, kind = f["url"], classify(f)
        fkey = cc.normalise_url(final_url)
        if seen is not None:
            if fkey in seen:
                return {"kind": "duplicate", "url": url, "title": anchor, "note": "", "summary": ""}
            seen.add(fkey)
        hit = vault_index().get(fkey)
        if hit:  # a tracking redirect that resolves to something already captured
            return {"kind": "existing", "url": url, "title": anchor or final_url, "note": hit, "summary": ""}
        if fkey not in keys and not claim({fkey}):
            return {"kind": "existing", "url": url, "title": anchor or final_url, "note": "", "summary": ""}
        keys.add(fkey)
        if kind in ("pdf", "docx", "epub"):
            name = urlsplit(final_url).path.rsplit("/", 1)[-1] or "document"
            if "." not in name:
                name += "." + ("pdf" if kind == "pdf" else kind)
            if separate:
                d = store_document(name, f["data"], final_url, date_str, via, anchor)
                return {**d, "url": url}
            text, _ = cc.extract_text(name, f["data"])
            j = summarise(anchor or name, text) if text else {}
            return {"kind": "document", "url": url, "title": j.get("title") or anchor or name,
                    "summary": j.get("summary", ""), "note": "", "error": "" if text else "no extractable text"}
        if kind == "html":
            html = f["data"].decode(f["encoding"] or "utf-8", "replace")
            title = cc.page_title(html) or anchor or cc.title_from_url(final_url)
            text = cc.html_to_text(html)
            j = summarise(title, text) if text else {}
            res = {"kind": "article", "url": url, "title": (j.get("title") or title).strip(), "summary": j.get("summary", ""),
                   "tags": j.get("tags", []), "note": "",
                   "error": "" if text else "page had no extractable text (JavaScript-rendered?)"}
        else:
            res = {"kind": "failed", "url": url, "title": anchor or cc.title_from_url(final_url), "summary": "", "note": "",
                   "error": f"unsupported content type {f['ctype'] or 'unknown'}"}
    if separate and res["kind"] in ("article", "failed"):
        path = unique_path(READING_DIR, res["title"], cc.normalise_url(url))
        write_new(path, cc.render_article_note(res["title"], url, final_url, res["summary"], res.get("tags", []),
                                               date_str, via, user_note, res.get("error", "")))
        res["note"] = rel(path)
        for k in keys | {cc.normalise_url(final_url)}:
            _index["map"][k] = res["note"]
    return res


def store_attachments(files, date_str: str, via: str):
    """-> (lines for the email note, [document results])."""
    lines, docs = [], []
    for name, ctype, data in files:
        low = name.lower()
        if low.endswith(cc.DOC_EXTS):
            d = store_document(name, data, "attachment", date_str, via)
            docs.append(d)
            lines.append(f"- {cc.wikilink(d['note'], d['title'])}" + (f" ({d['error']})" if d["error"] else ""))
        elif low.endswith(cc.IMAGE_EXTS):
            if len(data) < 20_000:
                continue  # signature logos and tracking pixels
            FILES_DIR.mkdir(parents=True, exist_ok=True)
            p = FILES_DIR / f"{date_str}-{cc.safe_filename(name)}"
            p.write_bytes(data)
            lines.append(f"- ![[{p.relative_to(VAULT)}]]")
        else:
            lines.append(f"- not stored: {cc.safe_filename(name)} ({ctype or 'unknown type'})")
    return lines, docs


# ---------------------------------------------------------------- the four handlers
def message_parts(ctx):
    html = ctx["fields"].get("body-html") or ""
    plain = (ctx["fields"].get("body-plain") or "").strip()
    return html, plain, plain or cc.html_to_text(html)


def handle_note(ctx) -> list:
    _, _, body = message_parts(ctx)
    subject = cc.strip_fwd(ctx["subject"]) or f"Note {ctx['now']:%H%M}"
    att_lines, _ = store_attachments(ctx["files"], ctx["date"], "note@")
    path = unique_path(INBOX_DIR, f"{ctx['date']} {subject}", ctx["mid"])
    write_new(path, cc.render_email_note(subject, ctx["from"], ctx["date"], "note", body, "", [], att_lines, []))
    return [f"Saved note '{subject}' to {rel(path)}"] + ([f"{len(att_lines)} attachment(s) stored"] if att_lines else [])


def handle_inbox(ctx) -> list:
    html, plain, body = message_parts(ctx)
    subject = cc.strip_fwd(ctx["subject"]) or "(no subject)"
    links = cc.extract_links(html, plain, INGEST_DOMAIN, limit=80)
    separate = len(links) <= SEPARATE_MAX
    seen, results, rest = set(), [], []
    for i, l in enumerate(links):
        if len(results) >= MAX_LINKS["inbox"]:
            rest = links[i:]
            break
        r = process_link(l, ctx["date"], "inbox@", separate, seen=seen)
        if r["kind"] != "duplicate":
            results.append(r)
    att_lines, docs = store_attachments(ctx["files"], ctx["date"], "inbox@")
    link_lines, sections = [], []
    for r in results:
        label = r["title"] or r["url"]
        if r["kind"] == "existing":
            link_lines.append(f"- {cc.wikilink(r['note'], label)} (already in the vault)" if r["note"]
                              else f"- [{label}]({r['url']}) (being saved by another message)")
        elif separate:
            link_lines.append(f"- {cc.wikilink(r['note'], label)}" if r.get("note")
                              else f"- [{label}]({r['url']}) — {r.get('error', 'not saved')}")
        else:  # digest mode: the section below is the record, so the list only needs what has no section
            sections.append(cc.render_link_section(label, r["url"], r["summary"] or (f"*{r['error']}*" if r.get("error") else "")))
    link_lines += [f"- not processed (limit {MAX_LINKS['inbox']} articles): {l['url']}" for l in rest]
    path = unique_path(INBOX_DIR, f"{ctx['date']} {subject}", ctx["mid"])
    write_new(path, cc.render_email_note(subject, ctx["from"], ctx["date"], "inbox", body,
                                         one_line(subject, body) if len(body) > 300 else "", link_lines, att_lines, sections))
    mode = "separate notes" if separate else "one note, a section per link"
    out = [f"Saved '{subject}' to {rel(path)}"]
    if results:
        out.append(f"{len(results)} distinct link(s) as {mode}" + (f"; {len(rest)} not processed" if rest else ""))
    if docs:
        out.append(f"{len(docs)} attachment document(s) indexed")
    out += [f"  ! {r['url']}: {r['error']}" for r in results if r.get("error") and r["kind"] == "failed"][:8]
    return out


def handle_read(ctx) -> list:
    html, plain, body = message_parts(ctx)
    links = cc.extract_links(html, plain, INGEST_DOMAIN, limit=60)
    if not links:
        return ["read@: no links found in that message, nothing saved"]
    user_note = re.sub(r"\s+", " ", cc.PLAIN_URL_RE.sub("", plain)).strip()[:400]
    seen = set()
    results = [r for r in (process_link(l, ctx["date"], "read@", True, user_note, seen) for l in links[:MAX_LINKS["read"]])
               if r["kind"] != "duplicate"]
    out = []
    for r in results:
        if r["kind"] == "existing":
            out.append(f"Already in the vault: {r['note']}" if r["note"] else f"Being saved by another message: {r['url']}")
        elif r.get("note"):
            out.append(f"Saved '{r['title']}' -> {r['note']}" + (f" (!) {r['error']}" if r.get("error") else ""))
        else:
            out.append(f"Could not save {r['url']}: {r.get('error', 'unknown')}")
    if len(links) > MAX_LINKS["read"]:
        out.append(f"{len(links) - MAX_LINKS['read']} further link(s) not processed (limit {MAX_LINKS['read']})")
    return out


def zotero_item_for_url(link) -> dict:
    f = fetch(link["url"])
    kind = classify(f)
    if kind == "pdf":
        text, _ = cc.extract_text("x.pdf", f["data"])
        m = llm_json("Bibliographic metadata for this document. JSON only: "
                     '{"title":"","authors":["Last, First or organisation name"],"date":"YYYY or YYYY-MM-DD","item_type":"report|journalArticle|preprint|book|conferencePaper","publication":"","institution":"","abstract":"<two sentences, own words>"}\n\n'
                     + text[:5000])
        return {"title": m.get("title") or link["anchor"] or urlsplit(f["url"]).path.rsplit("/", 1)[-1],
                "item_type": m.get("item_type") or "report", "authors": [str(a) for a in (m.get("authors") or [])], "date": m.get("date") or "",
                "url": f["url"], "abstract": m.get("abstract") or "", "institution": m.get("institution") or "",
                "publication": m.get("publication") or "", "file_url": f["url"]}
    if kind != "html":
        raise FetchError(f"unsupported content type {f['ctype'] or 'unknown'}")
    html = f["data"].decode(f["encoding"] or "utf-8", "replace")
    meta = cc.meta_tags(html)
    first = lambda *ks: next((meta[k][0] for k in ks if meta.get(k) and meta[k][0]), "")
    title = first("citation_title", "og:title", "twitter:title") or cc.page_title(html) or link["anchor"]
    authors = meta.get("citation_author") or meta.get("author") or ([] if not first("article:author") else [first("article:author")])
    date = (first("citation_publication_date", "citation_date", "citation_online_date", "article:published_time",
                  "dc.date", "date") or "")[:10]
    journal, host = first("citation_journal_title"), urlsplit(f["url"]).netloc.lower()
    item_type = ("journalArticle" if journal else "preprint" if (first("citation_arxiv_id") or host in ("arxiv.org", "ssrn.com", "papers.ssrn.com", "osf.io"))
                 else "webpage")
    abstract = first("citation_abstract", "og:description", "description", "dc.description")
    if not title or not authors:  # fill what the page's own tags lack
        m = llm_json('Bibliographic metadata for this web page. JSON only: {"title":"","authors":["Last, First or organisation"],"date":""}\n\n'
                     f"{cc.page_title(html)}\n\n{cc.html_to_text(html)[:4000]}")
        title, authors, date = title or m.get("title", ""), authors or m.get("authors", []), date or m.get("date", "")
    return {"title": title, "item_type": item_type, "authors": [str(a) for a in authors], "date": date, "url": f["url"], "abstract": abstract,
            "publication": journal or first("og:site_name"), "file_url": first("citation_pdf_url") if item_type != "webpage" else ""}


def handle_zotero(ctx) -> list:
    html, plain, _ = message_parts(ctx)
    z = zc.Zotero()
    hint = cc.collection_hint(ctx["subject"], ctx["tag"])
    names = list(z.collections())
    collection = cc.match_collection(hint, names) if hint else None
    out = [f"Collection: {collection}" if collection else (f"No collection called '{hint}' (added without one)" if hint else "No collection given (added without one)")]
    n = 0
    for l in cc.extract_links(html, plain, INGEST_DOMAIN, limit=60)[:MAX_LINKS["zotero"]]:
        try:
            item = zotero_item_for_url(l)
            out.append(z.add(collection=collection or "", **item).split(". It appears")[0])
        except (FetchError, zc.ZoteroError) as e:
            out.append(f"FAILED {l['url']}: {e}")
        n += 1
    for name, ctype, data in ctx["files"]:
        low = name.lower()
        if not low.endswith((".pdf", ".docx", ".epub")):
            continue
        text, _ = cc.extract_text(name, data)
        m = llm_json("Bibliographic metadata for this document. JSON only: "
                     '{"title":"","authors":["Last, First or organisation"],"date":"","item_type":"report|journalArticle|preprint|book|conferencePaper","institution":"","abstract":"<two sentences, own words>"}\n\n'
                     + text[:5000])
        ctype_ok = {"pdf": "application/pdf", "epub": "application/epub+zip",
                    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}[low.rsplit(".", 1)[-1]]
        try:
            out.append(z.add(title=m.get("title") or cc.subject_without_hint(ctx["subject"]) or name, item_type=m.get("item_type") or "report",
                             authors=[str(a) for a in (m.get("authors") or [])], date=m.get("date") or "", abstract=m.get("abstract") or "",
                             institution=m.get("institution") or "", collection=collection or "",
                             file_url="attachment://" + cc.safe_filename(name),
                             fetch=lambda u, d=data, f=cc.safe_filename(name), t=ctype_ok: (d, f, t)).split(". It appears")[0])
        except zc.ZoteroError as e:
            out.append(f"FAILED attachment {name}: {e}")
        n += 1
    if not n:
        out.append("Nothing to add: no links or PDF/docx/epub attachments found")
    return out


HANDLERS = {"note": handle_note, "inbox": handle_inbox, "read": handle_read, "zotero": handle_zotero}


# ---------------------------------------------------------------- the message
def process(fields: dict, files: list) -> None:
    with work_slots:
        rec = parse_recipient(fields.get("recipient", ""), INGEST_DOMAIN)
        if not rec:
            log.info("Not a capture address: %s", fields.get("recipient"))
            return
        prefix, tag = rec
        status, from_addr, reason = cc.sender_auth(fields, ALLOWED, REQUIRE_DKIM)
        log.info("%s@ from %s: %s (%s)", prefix, from_addr, status, reason)
        if status != "ok":
            if status == "unverified":
                with state_lock:
                    st = load_state()
                    if time.time() - st.get("last_reject_notice", 0) > 3600:
                        st["last_reject_notice"] = time.time()
                        save_state(st)
                        notify(f"Email capture refused a message to {prefix}@ that claims to be from {from_addr}: "
                               f"{reason}. Nothing was saved.")
            return
        mid = fields.get("Message-Id") or fields.get("message-id") or (fields.get("timestamp", "") + fields.get("token", ""))
        with state_lock:
            st = load_state()
            if mid in st["processed"]:
                log.info("Already processed %s", mid)
                return
        now = datetime.now(timezone.utc)
        ctx = {"fields": fields, "files": files, "tag": tag, "from": from_addr, "mid": mid, "now": now,
               "date": now.strftime("%Y-%m-%d"), "subject": fields.get("subject", "")}
        try:
            lines = HANDLERS[prefix](ctx)
        except Exception as e:
            log.exception("Capture failed for %s", mid)
            notify(f"Email capture FAILED for '{ctx['subject'][:80]}' sent to {prefix}@: {e}")
            return
        with state_lock:
            st = load_state()
            st["processed"].append(mid)
            save_state(st)
        notify(f"{prefix}@  " + "\n".join(lines))
        log.info("Done: %s", " | ".join(lines))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        log.info("%s - %s", self.address_string(), format % args)

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"email-capture ok")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        fields, files = cc.parse_multipart(self.headers.get("Content-Type", ""), raw)
        expect = hmac.new(SIGNING_KEY.encode(), f"{fields.get('timestamp', '')}{fields.get('token', '')}".encode(), hashlib.sha256).hexdigest()
        if not SIGNING_KEY or not hmac.compare_digest(expect, fields.get("signature", "")):
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")
        threading.Thread(target=process, args=(fields, files), daemon=True).start()


if __name__ == "__main__":
    log.info("Allowed senders: %s | DKIM required: %s", ", ".join(ALLOWED) or "(none)", REQUIRE_DKIM)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
