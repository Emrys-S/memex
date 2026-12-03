"""Add-only Zotero writer for the personal library, shared by the MCP server and the CLI.

Deliberately narrow: it can create items, attach a downloaded file and list collection names.
It cannot edit or delete anything. The API key is read from ZOTERO_API_KEY and never returned.
Because this is reachable from LLM agents (one behind a public login), downloads are SSRF-guarded:
http(s) only, no private / loopback / link-local / tailnet addresses, redirects re-checked, size and
type capped.
"""
import hashlib, ipaddress, json, mimetypes, os, socket, time, urllib.error, urllib.parse, urllib.request, uuid

API = "https://api.zotero.org"
MAX_BYTES = int(os.environ.get("ZOTERO_MAX_BYTES", 50 * 1024 * 1024))
MAX_ADDS_PER_HOUR = int(os.environ.get("ZOTERO_MAX_ADDS_PER_HOUR", 20))
ALLOWED_TYPES = {"application/pdf": b"%PDF", "application/epub+zip": b"PK",
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document": b"PK"}
BLOCKED_NETS = [ipaddress.ip_network(n) for n in ("100.64.0.0/10",)]  # CGNAT, includes the tailnet
AUDIT_LOG = os.environ.get("ZOTERO_AUDIT_LOG", "/data/audit.log")
_recent_adds = []


class ZoteroError(Exception):
    pass


def ip_blocked(ip):
    a = ipaddress.ip_address(ip)
    return (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast
            or a.is_unspecified or any(a in n for n in BLOCKED_NETS))


def check_url(url, resolve=socket.getaddrinfo):
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ZoteroError("Only http(s) URLs are allowed.")
    try:
        infos = resolve(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except OSError as e:
        raise ZoteroError(f"Cannot resolve {p.hostname}: {e}")
    for info in infos:
        if ip_blocked(info[4][0]):
            raise ZoteroError("URL resolves to a private or internal address; refusing.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def fetch_file(url, opener=None, resolve=socket.getaddrinfo):
    """Download a PDF/DOCX/EPUB, following up to 3 redirects, each re-validated."""
    opener = opener or urllib.request.build_opener(_NoRedirect)
    for _ in range(4):
        check_url(url, resolve)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (zotero-add)"})
        try:
            r = opener.open(req, timeout=60)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                url = urllib.parse.urljoin(url, e.headers["Location"])
                continue
            raise ZoteroError(f"Download failed: HTTP {e.code}")
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype == "application/octet-stream" or ctype not in ALLOWED_TYPES:
            ctype = mimetypes.guess_type(urllib.parse.urlparse(url).path)[0] or ctype
        if ctype not in ALLOWED_TYPES:
            raise ZoteroError(f"File type '{ctype}' not allowed (PDF, DOCX, EPUB only).")
        data = r.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ZoteroError(f"File larger than {MAX_BYTES // 1024 // 1024} MB; refusing.")
        if not data.startswith(ALLOWED_TYPES[ctype]):
            raise ZoteroError("File content does not match its type; refusing.")
        name = os.path.basename(urllib.parse.urlparse(url).path) or "download"
        return data, name, ctype
    raise ZoteroError("Too many redirects.")


class Zotero:
    def __init__(self, key=None, http=None):
        self.key = key or os.environ.get("ZOTERO_API_KEY", "")
        if not self.key:
            raise ZoteroError("ZOTERO_API_KEY is not set.")
        self.http = http or self._http
        self._uid = None

    def _http(self, method, url, body=None, headers=None):
        h = {"Zotero-API-Key": self.key, "Zotero-API-Version": "3"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=body, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read().decode()
                return r.status, (json.loads(raw) if raw[:1] in ("[", "{") else raw), dict(r.headers)
        except urllib.error.HTTPError as e:
            raise ZoteroError(f"Zotero API HTTP {e.code}: {e.read().decode()[:200]}")

    def _json(self, method, path, body, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        return self.http(method, API + path, json.dumps(body).encode(), h)

    @property
    def uid(self):
        if self._uid is None:
            _, me, _ = self.http("GET", API + "/keys/current", None, {})
            if not me["access"].get("user", {}).get("write"):
                raise ZoteroError("Key lacks write access to the personal library.")
            self._uid = me["userID"]
        return self._uid

    def collections(self):
        out, start = {}, 0
        while True:
            _, page, hdr = self.http("GET", f"{API}/users/{self.uid}/collections?limit=100&start={start}", None, {})
            out.update({c["data"]["name"]: c["key"] for c in page})
            start += 100
            if start >= int(hdr.get("Total-Results", 0)):
                return out

    def create_collection(self, name, parent=""):
        """Create a collection (top-level, or under an existing one named `parent`) if no collection
        of that name exists (not exposed over MCP)."""
        if name.lower() in {n.lower() for n in self.collections()}:
            return f"Collection '{name}' already exists."
        body = {"name": name}
        if parent:
            body["parentCollection"] = self._collection_key(parent)
        _, res, _ = self._json("POST", f"/users/{self.uid}/collections", [body],
                               {"Zotero-Write-Token": uuid.uuid4().hex})
        if res.get("failed"):
            raise ZoteroError(f"Could not create collection: {res['failed']}")
        where = f" under '{parent}'" if parent else ""
        return f"Created collection '{name}'{where} ({res['successful']['0']['key']})."

    def _collection_key(self, name):
        match = {n: k for n, k in self.collections().items() if n.lower() == name.lower()}
        if len(match) != 1:
            raise ZoteroError(f"Collection '{name}': {len(match)} matches")
        return next(iter(match.values()))

    def collection_items(self, name):
        _, items, _ = self.http("GET", f"{API}/users/{self.uid}/collections/{self._collection_key(name)}/items/top?limit=100", None, {})
        return [i["data"].get("title", "?") for i in items]

    def add_to_collection(self, title, collection):
        """Also file an existing item (found by exact title) in a collection, keeping its other collections."""
        key = self.find_existing(title)
        if not key:
            raise ZoteroError(f"No item titled '{title}' (not synced from the desktop app yet?).")
        _, it, _ = self.http("GET", f"{API}/users/{self.uid}/items/{key}", None, {})
        col = self._collection_key(collection)
        cols = list(it["data"].get("collections", []))
        if col in cols:
            return f"'{title}' already in '{collection}'."
        self._json("PATCH", f"/users/{self.uid}/items/{key}", {"collections": cols + [col]},
                   {"If-Unmodified-Since-Version": str(it["data"]["version"])})
        return f"Filed '{title}' in '{collection}'."

    def find_existing(self, title, url=""):
        q = urllib.parse.quote(title[:100])
        _, items, _ = self.http("GET", f"{API}/users/{self.uid}/items/top?q={q}&qmode=titleCreatorYear&limit=10", None, {})
        for it in items:
            d = it["data"]
            if d.get("title", "").strip().lower() == title.strip().lower() or (url and d.get("url") == url):
                return it["key"]
        return None

    def add(self, title, item_type="report", authors=(), date="", url="", abstract="", institution="",
            collection="", file_url="", publication="", allow_duplicate=False, fetch=fetch_file):
        title = title.strip()
        if not title:
            raise ZoteroError("A title is required.")
        now = time.time()
        _recent_adds[:] = [t for t in _recent_adds if now - t < 3600]
        if len(_recent_adds) >= MAX_ADDS_PER_HOUR:
            raise ZoteroError(f"Rate limit: {MAX_ADDS_PER_HOUR} additions per hour.")
        if not allow_duplicate:
            dup = self.find_existing(title, url)
            if dup:
                return f"Already in Zotero (item {dup}); nothing added."
        item = {"itemType": item_type, "title": title, "date": date, "url": url, "abstractNote": abstract,
                "creators": [{"creatorType": "author", "name": a} if "," not in a else
                             {"creatorType": "author", "lastName": a.split(",")[0].strip(),
                              "firstName": a.split(",", 1)[1].strip()} for a in authors]}
        if institution and item_type == "report":
            item["institution"] = institution
        pub_field = {"webpage": "websiteTitle", "blogPost": "blogTitle", "newspaperArticle": "publicationTitle",
                     "magazineArticle": "publicationTitle", "journalArticle": "publicationTitle"}.get(item_type)
        if publication and pub_field:
            item[pub_field] = publication
        if collection:
            cols = self.collections()
            match = {n: k for n, k in cols.items() if n.lower() == collection.lower()}
            if len(match) != 1:
                raise ZoteroError(f"Collection '{collection}' not found. Available: {', '.join(sorted(cols))}")
            item["collections"] = list(match.values())
        data = None
        if file_url:  # fetch first, so a bad file leaves nothing half-created
            data, fname, ctype = fetch(file_url)
        _, res, _ = self._json("POST", f"/users/{self.uid}/items", [item], {"Zotero-Write-Token": uuid.uuid4().hex})
        if res.get("failed"):
            raise ZoteroError(f"Zotero rejected the item: {res['failed']}")
        parent = res["successful"]["0"]["key"]
        _recent_adds.append(now)
        msg = f"Added '{title}' (item {parent})" + (f" to '{collection}'" if collection else "")
        if data is not None:
            self._attach(parent, fname, ctype, data)
            msg += f" with attached {ctype.split('/')[-1]} ({len(data) // 1024} KB)"
        self._audit(title, url or file_url, parent)
        return msg + ". It appears in the desktop app after its next sync."

    def _attach(self, parent, fname, ctype, data):
        _, res, _ = self._json("POST", f"/users/{self.uid}/items", [{
            "itemType": "attachment", "linkMode": "imported_file", "parentItem": parent,
            "title": fname, "contentType": ctype, "filename": fname}], {"Zotero-Write-Token": uuid.uuid4().hex})
        att = res["successful"]["0"]["key"]
        form = urllib.parse.urlencode({"md5": hashlib.md5(data).hexdigest(), "filename": fname,
                                       "filesize": len(data), "mtime": int(time.time() * 1000)}).encode()
        form_h = {"Content-Type": "application/x-www-form-urlencoded", "If-None-Match": "*"}
        _, auth, _ = self.http("POST", f"{API}/users/{self.uid}/items/{att}/file", form, form_h)
        if isinstance(auth, dict) and auth.get("exists"):
            return
        body = auth["prefix"].encode("latin1") + data + auth["suffix"].encode("latin1")
        urllib.request.urlopen(urllib.request.Request(auth["url"], data=body, method="POST",
                                                      headers={"Content-Type": auth["contentType"]}), timeout=300).read()
        self.http("POST", f"{API}/users/{self.uid}/items/{att}/file", ("upload=" + auth["uploadKey"]).encode(), form_h)

    def _audit(self, title, source, key):
        try:
            with open(AUDIT_LOG, "a") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "title": title[:120],
                                    "source": source[:200], "item": key}) + "\n")
        except OSError:
            pass
