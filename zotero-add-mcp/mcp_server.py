#!/usr/bin/env python3
"""MCP server exposing add-only Zotero tools to LibreChat and Goose over SSE.

The Zotero write key stays inside this container (ZOTERO_API_KEY, delivered by sops-deploy.sh), so
neither agent ever sees it, unlike keys an agent re-discovers through a shell. Same MCP wrapper as
second-brain-mcp. Bearer-token auth (MCP_TOKEN) is wired at deploy time to match that server.
"""
import hmac
import os

from mcp.server.mcpserver import MCPServer

from zotero_core import Zotero, ZoteroError

mcp = MCPServer("zotero-add")

# Bearer-token auth, same pattern as second-brain-mcp: a plain ASGI wrapper (Starlette's
# BaseHTTPMiddleware buffers bodies and breaks SSE) that fails closed when no token is set.
MCP_AUTH_TOKEN = os.environ.get("MCP_AUTH_TOKEN", "")


class BearerAuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = dict(scope.get("headers") or []).get(b"authorization", b"").decode("utf-8", "replace")
        if not MCP_AUTH_TOKEN or not hmac.compare_digest(supplied, f"Bearer {MCP_AUTH_TOKEN}"):
            from starlette.responses import PlainTextResponse
            await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _zotero():
    return Zotero()


@mcp.tool()
def add_to_zotero(
    title: str,
    item_type: str = "report",
    authors: list[str] = [],
    date: str = "",
    url: str = "",
    abstract: str = "",
    institution: str = "",
    collection: str = "",
    file_url: str = "",
    publication: str = "",
) -> str:
    """Add one item to the user's personal Zotero library (add-only: this tool cannot edit or delete).

    Use when the user asks to save a paper, report or web page to Zotero. Supply only metadata you
    actually know: never invent authors, dates or abstracts, and leave a field empty if unsure.
    A duplicate (same title or URL) is detected and not added twice.

    Args:
        title: Exact title of the item.
        item_type: report (default), webpage, journalArticle, book, conferencePaper, blogPost, ...
        authors: Personal names as "Last, First", or an organisation name as a single string.
        date: Publication date as YYYY, YYYY-MM or YYYY-MM-DD, if known.
        url: Landing page or canonical URL of the item.
        abstract: Short abstract or description, only if taken from the source.
        institution: Publishing organisation (used for reports).
        collection: Name of an existing collection to file it in, e.g. "AI Governance".
            Call list_zotero_collections first if unsure of the name.
        publication: Website, newspaper or journal name for webpage, article and blog items.
        file_url: Direct link to a PDF, DOCX or EPUB to download and attach (public http(s) only;
            max 50 MB; private or internal addresses are refused).

    Returns:
        A one-line confirmation, or the reason nothing was added.
    """
    try:
        return _zotero().add(title, item_type, authors, date, url, abstract, institution, collection,
                             file_url, publication)
    except ZoteroError as e:
        return f"Not added: {e}"


@mcp.tool()
def list_zotero_collections() -> str:
    """List the names of the collections in the user's personal Zotero library, for use with add_to_zotero."""
    try:
        return "\n".join(sorted(_zotero().collections()))
    except ZoteroError as e:
        return f"Error: {e}"


if __name__ == "__main__":
    import uvicorn

    if not MCP_AUTH_TOKEN:
        print("WARNING: MCP_AUTH_TOKEN not set -- server will refuse ALL requests (fail-closed).", flush=True)
    sse_app = mcp.sse_app(host="0.0.0.0")           # /sse  (LibreChat)
    http_app = mcp.streamable_http_app(host="0.0.0.0")  # /mcp  (Goose)

    async def router(scope, receive, send):
        if scope["type"] == "lifespan" or (scope["type"] == "http" and (
                scope["path"] == "/mcp" or scope["path"].startswith("/mcp/"))):
            await http_app(scope, receive, send)
        else:
            await sse_app(scope, receive, send)

    uvicorn.run(BearerAuthMiddleware(router), host="0.0.0.0", port=int(os.environ.get("MCP_PORT", "8422")),
                log_level=mcp.settings.log_level.lower())
