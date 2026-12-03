"""capture_core.py -- pure helpers for the email capture service (stdlib only; no network, no files except in-memory).

Everything that decides something lives here so it can be unit-tested: who may send, where a message goes, which
links are worth fetching, what a note looks like. capture_watcher.py does the I/O.
"""
import html as htmllib
import io
import json
import re
import zipfile
from email.parser import BytesParser
from email.policy import default as email_policy
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import newsletter_registry as nreg
from capture_dispatch import addr_of

TAG_RE = re.compile(r"<[^>]+>")
ANCHOR_RE = re.compile(r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
PLAIN_URL_RE = re.compile(r"https?://[^\s<>\"'\]\[)]+", re.I)

DOC_EXTS = (".pdf", ".docx", ".epub", ".txt", ".md", ".html", ".htm")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic")
MAX_TEXT_CHARS = 100_000

TRACKING_PARAM = re.compile(
    r"^(utm_.*|fbclid|gclid|dclid|msclkid|igshid|_hsenc|_hsmi|mkt_tok|vero_id|ref_src|ref_url|s_cid|trk|"
    r"oly_enc_id|oly_anon_id|mc_cid|mc_eid)$", re.I)

# Hosts that are never the substance of a message. Click-tracking redirectors (list-manage.com, mailchimp, sendgrid)
# are deliberately NOT here: in a Mailchimp newsletter they are the only link form, and the admin-link filter
# (unsubscribe / preferences, by URL or anchor text) is what keeps subscription links from being fetched.
SKIP_HOSTS = ("facebook.com", "twitter.com", "x.com", "instagram.com", "tiktok.com", "apps.apple.com",
              "play.google.com", "linkedin.com/company", "linkedin.com/showcase", "youtube.com/channel",
              # Mailchimp housekeeping: the web copy of the same issue, the signup page, "why did I get this", open pixel
              "campaign-archive.com", "list-manage.com/about", "list-manage.com/subscribe", "list-manage.com/track/open")
SKIP_ANCHOR = re.compile(
    r"^(view in browser|view online|read online|view this (email|message|newsletter)( (in|on) (your |the )?browser| online)?|"
    r"privacy policy|terms( of service)?|advertise with us|follow us|"
    r"subscribe( now)?|share|forward|sponsor(ed)?|contact us|why did i get this\??)$", re.I)
GENERIC_ANCHOR = re.compile(r"^(read more|more|link|here|click here|learn more|continue reading|full (story|article|report))\b", re.I)


def useful_anchor(a: str) -> str:
    """An anchor worth using as a title fallback ('Read more' is not)."""
    a = (a or "").strip(" \t*•-–·■➔→>")
    return "" if (len(a) < 4 or GENERIC_ANCHOR.match(a)) else a


def title_from_url(url: str) -> str:
    """A readable fallback title when a page could not be fetched: 'Best bike lock (nytimes.com)'."""
    p = urlsplit(url)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    segs = [x for x in p.path.split("/") if x]
    words = re.sub(r"[-_+]+", " ", unquote(re.sub(r"\.\w{2,5}$", "", segs[-1]))).strip() if segs else ""
    if not words or re.fullmatch(r"[\d\s]+|[a-f0-9]{8,}", words):
        return host
    return f"{words[:1].upper()}{words[1:]} ({host})"


# ---------------------------------------------------------------- text helpers
def html_to_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", html or "")
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n\n", text)
    text = htmllib.unescape(TAG_RE.sub("", text))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def page_title(html: str) -> str:
    for pat in (r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']'):
        m = re.search(pat, html or "", re.I)
        if m:
            return htmllib.unescape(m.group(1)).strip()
    m = TITLE_RE.search(html or "")
    return re.sub(r"\s+", " ", htmllib.unescape(TAG_RE.sub("", m.group(1)))).strip() if m else ""


def meta_tags(html: str) -> dict:
    """citation_* / og: / article: meta values (lists for repeated tags such as citation_author)."""
    out = {}
    for tag in re.findall(r"<meta\b[^>]*>", html or "", re.I):
        name = re.search(r'(?:name|property)=["\']([^"\']+)["\']', tag, re.I)
        content = re.search(r'content=["\']([^"\']*)["\']', tag, re.I)
        if name and content:
            out.setdefault(name.group(1).lower(), []).append(htmllib.unescape(content.group(1)).strip())
    return out


def yq(s) -> str:
    """A YAML-safe double-quoted scalar."""
    return json.dumps("" if s is None else str(s), ensure_ascii=False)


def safe_stem(s: str, n: int = 80) -> str:
    s = re.sub(r'[\\/:*?"<>|#^\[\]]', "", s or "")
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ")
    return (s[:n].rstrip(". ") or "untitled")


def safe_filename(name: str) -> str:
    base = re.sub(r"[^\w.\- ]", "_", (name or "file").rsplit("/", 1)[-1]).strip() or "file"
    stem, dot, ext = base.rpartition(".")
    if not dot:
        return base[:100]
    return (stem[: 100 - len(ext) - 1] or "file") + "." + ext.lower()


# ---------------------------------------------------------------- who may send
def headers_of(fields: dict):
    try:
        return [(str(h[0]), str(h[1])) for h in json.loads(fields.get("message-headers") or "[]")]
    except Exception:
        return []


def sender_auth(fields: dict, allowlist, require_dkim: bool = True):
    """-> (status, from_addr, reason). status: 'ok' | 'unlisted' | 'unverified'.

    'unlisted': the From address is not one of yours -- dropped silently (it is probably spam).
    'unverified': it IS one of your addresses but the message is not provably from it -- a forgery, or a mail host that
    does not authenticate for your domain.

    Proof is Mailgun's own verdict, read from the TOPMOST Authentication-Results header, which must name a Mailgun MX
    (mxa.mailgun.org...) as its authserv-id: DMARC pass, or a DKIM pass whose d= aligns with the From domain (a valid
    signature from an unrelated domain proves nothing, since a forger can sign with their own). Only the topmost header
    counts because the receiving MX prepends its own; an Authentication-Results line a forger put in the message sits
    below it and is ignored. (Observed live 2026-11-03: `mxa.mailgun.org; dkim=pass header.d=gmail.com ...; spf=pass ...;
    dmarc=pass (...)`. Mailgun adds no X-Mailgun-Dkim-Check-Result to forwarded mail.)
    """
    from_addr = addr_of(fields.get("from") or fields.get("sender") or "")
    if from_addr not in {a.strip().lower() for a in allowlist}:
        return "unlisted", from_addr, "sender not on the allowlist"
    if not require_dkim:
        return "ok", from_addr, "authentication check disabled"
    hdrs = headers_of(fields)
    ars = [re.sub(r"\s+", " ", v) for n, v in hdrs if n.lower() == "authentication-results"]
    top = ars[0] if ars else ""
    authserv = top.split(";", 1)[0].strip().lower()
    from_dom = from_addr.rsplit("@", 1)[-1]
    domains = [d.lower() for d in re.findall(r"dkim=pass\s+header\.d=([^\s;]+)", top, re.I)]
    aligned = any(from_dom == d or from_dom.endswith("." + d) for d in domains)
    trusted = bool(re.fullmatch(r"mx[a-z0-9]*\.mailgun\.org", authserv))
    if trusted and (re.search(r"\bdmarc=pass\b", top, re.I) or aligned):
        return "ok", from_addr, "mailgun: " + ("dmarc pass" if re.search(r"\bdmarc=pass\b", top, re.I) else "dkim aligned")
    why = ("top Authentication-Results is %s" % (top[:300] or "absent")) + ("" if trusted or not top else
                                                                           " (not stamped by a Mailgun MX)")
    return "unverified", from_addr, why


def parse_multipart(content_type: str, raw: bytes):
    """Mailgun forward() body -> (fields, files). files = [(filename, content_type, bytes)]."""
    fields, files = {}, []
    if not content_type.startswith("multipart/form-data"):
        from urllib.parse import parse_qs
        return {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}, files
    msg = BytesParser(policy=email_policy).parsebytes(f"Content-Type: {content_type}\r\n\r\n".encode() + raw)
    for part in msg.iter_parts() if msg.is_multipart() else []:
        cd = part.get("Content-Disposition", "")
        m = re.search(r'name="([^"]+)"', cd)
        if not m:
            continue
        payload = part.get_payload(decode=True) or b""
        fn = re.search(r'filename="([^"]*)"', cd)
        if fn:
            files.append((fn.group(1), part.get_content_type(), payload))
        else:
            fields[m.group(1)] = payload.decode(part.get_content_charset() or "utf-8", "replace")
    return fields, files


# ---------------------------------------------------------------- subject hints (zotero@)
def strip_fwd(subject: str) -> str:
    return re.sub(r"^\s*((fwd?|re|tr|wg)\s*[:\-]\s*)+", "", subject or "", flags=re.I).strip()


def collection_hint(subject: str, tag: str) -> str:
    """The wanted Zotero collection: the +tag if any, else [Name] in the subject, else '#Name' at its end."""
    if tag:
        return re.sub(r"[-_]+", " ", tag).strip()
    m = re.search(r"\[([^\]]+)\]", subject or "") or re.search(r"#\s*([^#\n]+)$", subject or "")
    return m.group(1).strip() if m else ""


def subject_without_hint(subject: str) -> str:
    s = re.sub(r"\[[^\]]+\]", "", subject or "")
    s = re.sub(r"#\s*[^#\n]+$", "", s)
    return re.sub(r"\s+", " ", strip_fwd(s)).strip()


def norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def match_collection(hint: str, names):
    k = norm_key(hint)
    if not k:
        return None
    hits = [n for n in names if norm_key(n) == k]
    return hits[0] if len(hits) == 1 else None


# ---------------------------------------------------------------- links
def normalise_url(u: str) -> str:
    p = urlsplit((u or "").strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAM.match(k)]
    path = p.path if p.path in ("", "/") else p.path.rstrip("/")
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), path or "/", urlencode(q), ""))


def keep_link(url: str, anchor: str, ingest_domain: str = "", context: str = "") -> bool:
    low = (url or "").lower()
    if not low.startswith(("http://", "https://")):
        return False
    if nreg.is_admin_link(url, f"{anchor} {context}"):
        return False
    if any(h in low for h in SKIP_HOSTS):
        return False
    if ingest_domain and ingest_domain.lower() in low:
        return False
    if low.split("?")[0].endswith(IMAGE_EXTS):
        return False
    return not SKIP_ANCHOR.match((anchor or "").strip())


def extract_links(html: str, plain: str, ingest_domain: str = "", limit: int = 50):
    """Ordered, de-duplicated [{url, anchor}] from HTML anchors, then bare URLs in the plain text.

    A bare URL has no anchor unless it is rendered 'Title<https://...>' (the title is then taken from its line); the
    ~80 characters before it are used only to recognise subscription links, because a plain-text rendering of an HTML
    mail reads 'update your preferences<https://...>'."""
    seen, out = set(), []

    def add(url, anchor, context=""):
        url = htmllib.unescape(url).strip().rstrip(".,;:!?")
        key = normalise_url(url)
        if key in seen or not keep_link(url, anchor, ingest_domain, context):
            return
        seen.add(key)
        out.append({"url": url, "anchor": anchor})

    for href, inner in ANCHOR_RE.findall(html or ""):
        anchor = re.sub(r"\s+", " ", htmllib.unescape(TAG_RE.sub("", inner))).strip()
        if len(anchor) >= 4:  # icon-only / empty anchors are decoration
            add(href, anchor)
    text = plain or ""
    for m in PLAIN_URL_RE.finditer(text):
        # mail clients render a link in plain text as 'Title<https://...>': take that title from the same line
        line = text[:m.start()].rsplit("\n", 1)[-1]
        anchor = re.sub(r"^[\s*•\-–·■]+", "", line[:-1]).strip() if line.endswith("<") else ""
        add(m.group(0), anchor if len(anchor) <= 200 else "", text[max(0, m.start() - 80):m.start()])
    return out[:limit]


# ---------------------------------------------------------------- documents
def extract_text(name: str, data: bytes):
    """-> (text, note). PDF needs pymupdf (imported lazily). Text is capped at MAX_TEXT_CHARS."""
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    text, note = "", ""
    try:
        if ext == ".pdf":
            import fitz
            with fitz.open(stream=data, filetype="pdf") as doc:
                pages = [p.get_text() for p in doc]
            text = "\n\n".join(pages)
            if len(text.strip()) < 50 * max(1, len(pages)) // 5:
                note = "little or no extractable text (scanned PDF?)"
        elif ext == ".docx":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                xml = z.read("word/document.xml").decode("utf-8", "replace")
            xml = re.sub(r"</w:p>", "\n", re.sub(r"<w:(tab|br)\s*/>", " ", xml))
            text = htmllib.unescape(TAG_RE.sub("", xml))
        elif ext == ".epub":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                parts = [html_to_text(z.read(n).decode("utf-8", "replace"))
                         for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))]
            text = "\n\n".join(parts)
        elif ext in (".html", ".htm"):
            text = html_to_text(data.decode("utf-8", "replace"))
        elif ext in (".txt", ".md"):
            text = data.decode("utf-8", "replace")
    except Exception as e:  # a corrupt file must not lose the message
        return "", f"text extraction failed: {e}"
    text = text.strip()
    if len(text) > MAX_TEXT_CHARS:
        text, note = text[:MAX_TEXT_CHARS], f"text truncated to the first {MAX_TEXT_CHARS:,} characters"
    return text, note


# ---------------------------------------------------------------- notes
def _front(fields: dict, tags) -> list:
    out = ["---"]
    for k, v in fields.items():
        out.append(f"{k}: {v}")
    out += ["tags:"] + [f"  - {t}" for t in tags] + ["related:", "status: inbox", "---", ""]
    return out


def wikilink(path: str, label: str = "") -> str:
    path = re.sub(r"\.md$", "", path)
    return f"[[{path}|{label}]]" if label else f"[[{path}]]"


def render_article_note(title, url, final_url, summary, tags, date_str, via, user_note="", error=""):
    fm = _front({"title": yq(title), "source": "email", "kind": "article", "link": yq(url),
                 "captured": date_str, "via": yq(via)}, ["email", "reading-list"] + list(tags or []))
    body = [f"# [{title}]({url})", ""]
    if user_note:
        body += [f"> **Note when sent:** {user_note}", ""]
    if summary:
        body += ["## Summary", "", summary, ""]
    if error:
        body += [f"*Fetch incomplete: {error}. Retried weekly by the link-review job.*", ""]
    if final_url and normalise_url(final_url) != normalise_url(url):
        body += [f"Resolved to: {final_url}", ""]
    return "\n".join(fm + body)


def render_document_note(title, source, file_rel, summary, text, note, date_str, via, tags=()):
    fm = _front({"title": yq(title), "source": "email", "kind": "document", "link": yq(source if source.startswith("http") else ""),
                 "file": yq(file_rel), "captured": date_str, "via": yq(via)}, ["email", "document"] + list(tags))
    body = [f"# {title}", "", f"File: {wikilink(file_rel)}" + (f" · Source: {source}" if source.startswith("http") else ""), ""]
    if summary:
        body += ["## Summary", "", summary, ""]
    if note:
        body += [f"*{note}*", ""]
    if text:
        body += ["## Text", "", text, ""]
    return "\n".join(fm + body)


def render_link_section(title, url, summary, existing_note=""):
    """One `## ` section per link in digest mode -- the indexer splits on `## `, so each link is its own search hit."""
    lines = [f"## [{title}]({url})", ""]
    if existing_note:
        lines += [f"Already in the vault: {wikilink(existing_note)}", ""]
    elif summary:
        lines += [summary, ""]
    else:
        lines += ["*Not fetched.*", ""]
    return "\n".join(lines)


def render_email_note(subject, from_addr, date_str, prefix, body, summary, link_lines, attachment_lines, sections):
    fm = _front({"title": yq(subject), "source": "email", "kind": "message", "prefix": prefix,
                 "from": yq(from_addr), "date": date_str}, ["email"])
    out = fm + [f"# {subject}", "", f"**From:** {from_addr}  ", f"**Date:** {date_str}", ""]
    if summary:
        out += ["## Summary", "", summary, ""]
    out += ["## Message", "", body.strip(), ""]
    if link_lines:
        out += ["## Links", ""] + link_lines + [""]
    if attachment_lines:
        out += ["## Attachments", ""] + attachment_lines + [""]
    out += sections
    return "\n".join(out)
