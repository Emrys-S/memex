#!/usr/bin/env python3
"""
dpa_search.py
-------------
Optional external source for second-brain-mcp: Digital Policy Alert (DPA)
policy events, fetched live from DPA's REST API and returned as a SEPARATE,
UNSCORED section -- never merged into, or ranked against, the user's own
material (notes, Zotero).

What DPA's API actually does (probed 2026-11-25, not assumed):
  * POST https://api.globaltradealert.org/api/v1/dpa/events/
    auth header  Authorization: APIKey <key>
    body         {"request_data": {"query": "<text>"}, "limit": N, "offset": 0}
  * `query` is phrase/keyword matching, NOT semantic: "digital identity" and
    "biometric data" match, "children online safety" and "refugees" return 0.
    So a natural-language question is turned into a few short queries.
  * Slow: 7-30 s per call. Callers must run this concurrently with the
    second-brain search and give it a deadline.
  * Demo tier: 1000 calls/day. Each lookup makes at most MAX_QUERIES calls.

Never raises: any failure becomes a short note so the scored results still return.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait

API_URL = os.environ.get("DPA_API_URL", "https://api.globaltradealert.org/api/v1/dpa/events/")
MAX_QUERIES = 3
PER_QUERY_LIMIT = 8
SHOW_LIMIT = 6
CALL_TIMEOUT = 28          # seconds, per HTTP call
CACHE_TTL = 3600           # seconds
_cache: dict = {}

_STOP = set("""a about above after again against all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having he her here
hers him his how i if in into is it its just me more most my no nor not now of off on once only or other our out over own
same she should so some such than that the their them then there these they this those through to too under until up very
was we were what when where which while who whom why will with would you your tell find show search look give want need
know please memex brain second notes note research evidence sources source paper papers article articles anything
something regarding related relevant""".split())


def enabled() -> bool:
    return bool(os.environ.get("DPA_API_KEY", "").strip())


def build_queries(question: str) -> list:
    """Turn a natural-language question into up to MAX_QUERIES short search strings."""
    toks = re.findall(r"[A-Za-z][A-Za-z\-']+", question)
    # keep 3+ letter words, plus 2-letter acronyms typed in capitals (AI, ID, EU, UK, US)
    words = [t.lower() for t in toks if (len(t) >= 3 or t.isupper()) and t.lower() not in _STOP]
    seen, content = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            content.append(w)
    if not content:
        return []
    if len(content) == 1:
        return content
    # DPA matches phrases: adjacent two-word phrases are precise ("digital identity",
    # "biometric data"); single words are noisy and 3+ word phrases usually return nothing.
    bigrams = [content[i] + " " + content[i + 1] for i in range(len(content) - 1)]
    order = {b: i for i, b in enumerate(bigrams)}
    queries = sorted(bigrams, key=lambda b: (-len(b), order[b]))[:MAX_QUERIES]
    return queries[:MAX_QUERIES]


def _call(q: str) -> list:
    body = json.dumps({"request_data": {"query": q}, "limit": PER_QUERY_LIMIT, "offset": 0}).encode()
    req = urllib.request.Request(
        API_URL, body,
        {"Content-Type": "application/json", "Authorization": "APIKey " + os.environ["DPA_API_KEY"].strip()},
    )
    with urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
        data = json.loads(r.read())
    return data if isinstance(data, list) else []


def _merge(per_query: dict) -> list:
    """Dedupe by event id; rank by how many of the queries matched, then newest date."""
    by_id = {}
    for q, events in per_query.items():
        for e in events:
            ent = by_id.setdefault(e["id"], {"event": e, "hits": 0})
            ent["hits"] += 1
    ranked = sorted(by_id.values(), key=lambda x: (x["hits"], x["event"].get("date") or ""), reverse=True)
    return [x["event"] for x in ranked]


def lookup(question: str, deadline=None) -> tuple:
    """Return (events, note). `deadline` is an absolute time.time() value."""
    if not enabled():
        return [], ""
    queries = build_queries(question)
    if not queries:
        return [], "no searchable keywords in the question"
    key = tuple(queries)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1], ""
    pool = ThreadPoolExecutor(max_workers=len(queries))
    futs = {pool.submit(_call, q): q for q in queries}
    timeout = None if deadline is None else max(1.0, deadline - time.time())
    done, not_done = wait(futs, timeout=timeout)
    per_query, errors = {}, 0
    for f in done:
        try:
            per_query[futs[f]] = f.result()
        except urllib.error.HTTPError as e:
            errors += 1
            if e.code in (401, 403):
                pool.shutdown(wait=False, cancel_futures=True)
                return [], f"DPA rejected the API key (HTTP {e.code})"
            if e.code == 429:
                pool.shutdown(wait=False, cancel_futures=True)
                return [], "DPA rate/daily limit reached"
        except Exception:
            errors += 1
    pool.shutdown(wait=False, cancel_futures=True)
    events = _merge(per_query)
    note = ""
    if not_done:
        note = f"DPA was slow: {len(not_done)} of {len(queries)} lookups timed out"
    elif errors and not per_query:
        note = "DPA unavailable"
    if per_query and not not_done and not errors:
        _cache[key] = (time.time(), events)
    return events, note


def format_section(events: list, note: str, queries_hint: str = "") -> str:
    """Render the separate, unscored DPA section ('' when DPA is off and silent)."""
    bar = "=" * 8
    head = (f"{bar} Digital Policy Alert -- EXTERNAL database, not from your notes or library. "
            f"Keyword matches, unscored; not comparable with the scored results above. {bar}")
    if not events:
        if not note:
            return f"{head}\nNo matching DPA policy events found for these keywords."
        return f"{head}\n({note}.)"
    lines = [head]
    if note:
        lines.append(f"({note}; showing what arrived.)")
    for i, e in enumerate(events[:SHOW_LIMIT], start=1):
        who = ", ".join(x.get("name", "") for x in e.get("implementers", [])) or "n/a"
        meta = " | ".join(x for x in [e.get("date"), who, e.get("policy_area"), e.get("status")] if x)
        lines.append(f"D{i}. {e.get('title', '').strip()}")
        lines.append(f"    {meta}")
        if e.get("url"):
            lines.append(f"    Event:  {e['url']}")
        if e.get("intervention_url"):
            lines.append(f"    Policy change: {e['intervention_url']}")
        lines.append("")
    return "\n".join(lines).rstrip()
