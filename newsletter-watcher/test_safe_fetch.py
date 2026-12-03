import unittest

import requests

import safe_fetch as sf


def resolver(mapping):
    def r(host, port):
        if host not in mapping:
            raise OSError("no such host")
        return [(2, 1, 6, "", (ip, port)) for ip in mapping[host]]
    return r


class Resp:
    def __init__(self, status=200, body=b"hello", location=None):
        self.status_code, self.headers, self._body = status, ({"Location": location} if location else {}), body
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    def close(self):
        self.closed = True

    @property
    def text(self):
        return self._content.decode()


PUBLIC = resolver({"example.com": ["93.184.216.34"], "evil.test": ["10.0.0.5"], "mixed.test": ["93.184.216.34", "127.0.0.1"],
                   "ts.test": ["100.101.102.103"], "v6.test": ["::ffff:127.0.0.1"], "meta.test": ["169.254.169.254"]})


class IpBlocked(unittest.TestCase):
    def test_blocks(self):
        for ip in ("127.0.0.1", "10.1.2.3", "192.168.1.10", "172.16.0.1", "169.254.169.254", "100.64.0.1",
                   "100.101.102.103", "0.0.0.0", "::1", "fe80::1", "::ffff:127.0.0.1", "::ffff:192.168.1.1", "fd00::1"):
            self.assertTrue(sf.ip_blocked(ip), ip)

    def test_allows_public(self):
        for ip in ("93.184.216.34", "8.8.8.8", "2606:4700:4700::1111"):
            self.assertFalse(sf.ip_blocked(ip), ip)


class CheckUrl(unittest.TestCase):
    def test_scheme(self):
        for u in ("file:///etc/passwd", "ftp://example.com/", "gopher://example.com", "javascript:alert(1)", "http://"):
            with self.assertRaises(sf.UnsafeURL):
                sf.check_url(u, PUBLIC)

    def test_internal_hosts(self):
        for u in ("http://evil.test/", "http://mixed.test/", "http://ts.test/", "http://v6.test/", "http://meta.test/latest"):
            with self.assertRaises(sf.UnsafeURL):
                sf.check_url(u, PUBLIC)

    def test_unresolvable(self):
        with self.assertRaises(sf.UnsafeURL):
            sf.check_url("http://nonexistent.test/", PUBLIC)

    def test_ok(self):
        sf.check_url("https://example.com/a", PUBLIC)


class Get(unittest.TestCase):
    def test_plain(self):
        calls = []

        def getter(url, **kw):
            calls.append((url, kw))
            return Resp(body=b"page")
        r = sf.get("https://example.com/a", resolve=PUBLIC, getter=getter)
        self.assertEqual(r.text, "page")
        self.assertFalse(calls[0][1]["allow_redirects"])

    def test_refuses_internal_without_connecting(self):
        def getter(url, **kw):
            raise AssertionError("must not connect")
        with self.assertRaises(sf.UnsafeURL):
            sf.get("http://evil.test/", resolve=PUBLIC, getter=getter)

    def test_redirect_to_internal_is_blocked(self):
        seen = []

        def getter(url, **kw):
            seen.append(url)
            return Resp(302, location="http://meta.test/latest/meta-data/") if "example.com" in url else Resp()
        with self.assertRaises(sf.UnsafeURL):
            sf.get("https://example.com/r", resolve=PUBLIC, getter=getter)
        self.assertEqual(seen, ["https://example.com/r"])

    def test_relative_redirect_followed(self):
        pages = {"https://example.com/a": Resp(301, location="/b"), "https://example.com/b": Resp(body=b"B")}
        r = sf.get("https://example.com/a", resolve=PUBLIC, getter=lambda u, **kw: pages[u])
        self.assertEqual(r.text, "B")

    def test_redirect_loop(self):
        with self.assertRaises(requests.TooManyRedirects):
            sf.get("https://example.com/a", resolve=PUBLIC, getter=lambda u, **kw: Resp(302, location="/a"))

    def test_size_cap(self):
        with self.assertRaises(requests.RequestException):
            sf.get("https://example.com/a", resolve=PUBLIC, max_bytes=10, getter=lambda u, **kw: Resp(body=b"x" * 100))

    def test_http_error(self):
        with self.assertRaises(requests.HTTPError):
            sf.get("https://example.com/a", resolve=PUBLIC, getter=lambda u, **kw: Resp(404))

    def test_decimal_ip_host_is_checked_by_resolution(self):
        r = resolver({"2130706433": ["127.0.0.1"]})
        with self.assertRaises(sf.UnsafeURL):
            sf.get("http://2130706433/", resolve=r, getter=lambda u, **kw: Resp())


if __name__ == "__main__":
    unittest.main()
