import unittest, urllib.error

import zotero_core as z


def resolver(ip):
    return lambda host, port: [(0, 0, 0, "", (ip, port))]


class UrlGuard(unittest.TestCase):
    def test_blocks_internal_addresses(self):
        for ip in ("127.0.0.1", "192.168.1.10", "10.0.0.5", "172.16.3.4", "169.254.169.254", "100.101.102.103", "::1"):
            with self.assertRaises(z.ZoteroError, msg=ip):
                z.check_url("http://example.com/x.pdf", resolver(ip))

    def test_allows_public_and_rejects_schemes(self):
        z.check_url("https://example.com/x.pdf", resolver("93.184.216.34"))
        for bad in ("file:///etc/passwd", "ftp://example.com/x", "gopher://x"):
            with self.assertRaises(z.ZoteroError):
                z.check_url(bad, resolver("93.184.216.34"))

    def test_redirect_to_internal_is_blocked(self):
        class Op:
            def open(self, req, timeout=0):
                raise urllib.error.HTTPError(req.full_url, 302, "found", {"Location": "http://192.168.1.10/a.pdf"}, None)
        calls = iter(["93.184.216.34", "192.168.1.10"])
        res = lambda host, port: [(0, 0, 0, "", (next(calls), port))]
        with self.assertRaises(z.ZoteroError):
            z.fetch_file("https://example.com/a.pdf", Op(), res)


class Resp:
    def __init__(self, ctype, data):
        self.headers = {"Content-Type": ctype}
        self._d = data

    def read(self, n=-1):
        return self._d[:n] if n > 0 else self._d


class Fetch(unittest.TestCase):
    pub = staticmethod(resolver("93.184.216.34"))

    def op(self, ctype, data):
        class Op:
            def open(self, req, timeout=0):
                return Resp(ctype, data)
        return Op()

    def test_pdf_ok(self):
        d, name, t = z.fetch_file("https://x.org/a.pdf", self.op("application/pdf", b"%PDF-1.4 hi"), self.pub)
        self.assertEqual((name, t), ("a.pdf", "application/pdf"))

    def test_rejects_html_and_mismatched_content(self):
        with self.assertRaises(z.ZoteroError):
            z.fetch_file("https://x.org/a", self.op("text/html", b"<html>"), self.pub)
        with self.assertRaises(z.ZoteroError):
            z.fetch_file("https://x.org/a.pdf", self.op("application/pdf", b"<html>not a pdf"), self.pub)

    def test_size_cap(self):
        old, z.MAX_BYTES = z.MAX_BYTES, 10
        try:
            with self.assertRaises(z.ZoteroError):
                z.fetch_file("https://x.org/a.pdf", self.op("application/pdf", b"%PDF" + b"0" * 50), self.pub)
        finally:
            z.MAX_BYTES = old


class AddFlow(unittest.TestCase):
    def setUp(self):
        z._recent_adds.clear()
        z.AUDIT_LOG = "/dev/null"
        self.calls = []

    def http(self, method, url, body=None, headers=None):
        self.calls.append((method, url))
        if url.endswith("/keys/current"):
            return 200, {"userID": 7, "access": {"user": {"write": True}}}, {}
        if "/collections" in url:
            return 200, [{"key": "COL1", "data": {"name": "AI Governance"}}], {"Total-Results": "1"}
        if "/items/top" in url:
            return 200, [{"key": "OLD1", "data": {"title": "Existing Paper", "url": ""}}], {}
        return 200, {"successful": {"0": {"key": "NEW1"}}, "failed": {}}, {}

    def test_duplicate_title_is_not_added(self):
        out = z.Zotero("k", self.http).add("existing paper")
        self.assertIn("Already in Zotero", out)
        self.assertFalse(any(m == "POST" for m, _ in self.calls))

    def test_adds_into_named_collection(self):
        out = z.Zotero("k", self.http).add("New Paper", collection="ai governance")
        self.assertIn("Added 'New Paper'", out)
        self.assertIn("AI Governance", out.replace("'ai governance'", "AI Governance"))

    def test_unknown_collection_lists_options(self):
        with self.assertRaisesRegex(z.ZoteroError, "AI Governance"):
            z.Zotero("k", self.http).add("New Paper", collection="Nope")

    def test_rate_limit(self):
        old, z.MAX_ADDS_PER_HOUR = z.MAX_ADDS_PER_HOUR, 1
        try:
            zot = z.Zotero("k", self.http)
            zot.add("Brand New One")
            with self.assertRaisesRegex(z.ZoteroError, "Rate limit"):
                zot.add("Brand New Two")
        finally:
            z.MAX_ADDS_PER_HOUR = old

    def test_key_without_write_access_is_refused(self):
        def ro(method, url, body=None, headers=None):
            return 200, {"userID": 7, "access": {"user": {"write": False}}}, {}
        with self.assertRaisesRegex(z.ZoteroError, "write access"):
            z.Zotero("k", ro).add("Anything")


if __name__ == "__main__":
    unittest.main()
