"""SSRF-guarded GET for links found in inbound email.

The newsletter inbox is reachable from the public internet, so anybody can send a message whose links point at
http://192.168.x.x, http://localhost:8384, the Tailscale range or a cloud metadata address. A plain requests.get would
fetch them from inside the NAS network and the page text would then be summarised into the vault.

Rules (same as email-capture/zotero_core.check_url): http(s) only; every address the host resolves to must be public
(no private, loopback, link-local, reserved, multicast, unspecified, or the 100.64.0.0/10 range that contains the
tailnet); redirects are followed by hand and every hop is re-checked; the body is size-capped.

Known limit: the name is resolved here and again by requests when it connects, so a hostile DNS server that answers
differently the second time (DNS rebinding) could still get through. Closing that needs connection pinning; accepted
for now because the response is only ever summarised, never returned to the sender.
"""
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import requests

BLOCKED_NETS = [ipaddress.ip_network(n) for n in ("100.64.0.0/10",)]
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5


class UnsafeURL(requests.RequestException):
    """The URL (or a redirect target) points somewhere we refuse to fetch."""


def ip_blocked(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if a.version == 6 and a.ipv4_mapped:  # ::ffff:127.0.0.1 and friends
        a = a.ipv4_mapped
    return (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast
            or a.is_unspecified or any(a in n for n in BLOCKED_NETS))


def check_url(url: str, resolve=socket.getaddrinfo) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise UnsafeURL("only http(s) URLs are allowed")
    try:
        infos = resolve(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except OSError as e:
        raise UnsafeURL(f"cannot resolve {p.hostname}: {e}")
    if not infos:
        raise UnsafeURL(f"{p.hostname} did not resolve")
    for info in infos:
        if ip_blocked(info[4][0]):
            raise UnsafeURL("address is private or internal; refusing")


def get(url: str, timeout: float = 20, headers=None, max_bytes: int = MAX_BYTES,
        resolve=socket.getaddrinfo, getter=requests.get) -> requests.Response:
    """requests.get with the guard above. Returns a Response whose .text/.content are the (capped) body."""
    cur = url
    for _ in range(MAX_REDIRECTS + 1):
        check_url(cur, resolve)
        r = getter(cur, timeout=timeout, headers=headers, stream=True, allow_redirects=False)
        try:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                cur = urljoin(cur, r.headers["Location"])
                continue
            r.raise_for_status()
            buf = bytearray()
            for chunk in r.iter_content(65536):
                buf += chunk
                if len(buf) > max_bytes:
                    raise requests.RequestException("response too large")
            r._content = bytes(buf)
            r._content_consumed = True
            return r
        finally:
            r.close()
    raise requests.TooManyRedirects("too many redirects")
