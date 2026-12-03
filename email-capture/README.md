# email-capture (2026-11-03)

Mail to a reserved address at the ingest domain is captured into the second brain. Everything else at the domain is
still a newsletter address (`newsletter-watcher/`).

| Address | Does |
|---|---|
| `inbox@` | Saves the message to `Inbox/Email/`. Up to 3 links become their own notes (`Resources/Email/Reading List/`); a message with more is treated like a newsletter issue: one note, each link as its own `## ` section (the indexer splits on `## `, so each is a separate search hit without a note per link). Links already in the vault (any source, tracking params stripped, redirects resolved) are referenced, not duplicated. |
| `read@` | One summarised note per link, nothing else. Any text you typed is kept as a note on each. |
| `zotero@` | Links and PDF/docx/epub attachments go to Zotero (`zotero_core.add`, same code and add-only key as `zotero-add-mcp`). Collection: `zotero+agentic-ai-governance@`, or `[Collection]` / `#Collection` in the subject. An unknown collection is reported, never guessed. |
| `note@` | Your text verbatim, no summary, no link fetching. |

Attachments (pdf, docx, epub, txt, md, html) are stored in `Resources/Email/Documents/files/` and a note holds the
extracted text, so search finds them. Linked documents get the same. Images over 20 KB are stored; signature logos are not.
Text under 400 characters is not summarised (the model invents summaries of nearly empty files).

## Security
- Reached only through the newsletter watcher, which checks Mailgun's signature, then forwards the original POST over the
  `newsletter-watcher_default` network; this service checks the signature again.
- `CAPTURE_ALLOWED_SENDERS` (compose): the From address must be listed, AND the TOPMOST `Authentication-Results` header must
  be stamped by a Mailgun MX (`mxa.mailgun.org`...) and show `dmarc=pass`, or `dkim=pass` with `header.d` aligned to the From
  domain. Only the topmost counts: a forger's own injected line sits below Mailgun's. (Mailgun adds no
  `X-Mailgun-Dkim-Check-Result` to forwarded mail; the first version assumed it and refused real mail on 2026-11-03.)
  Strangers are dropped silently; a listed address that fails verification is dropped and reported once an hour on Telegram,
  with the header it saw. `REQUIRE_DKIM=false` disables the check (debug only).
- All fetches use `zotero_core.check_url`: http(s) only, no private/loopback/tailnet addresses, redirects re-checked, size capped.
- Vault: `Resources` is mounted read-only (for the duplicate check); only `Resources/Email` and `Inbox/Email` are writable.

## Deploy
Build context needs `newsletter_registry.py` (from `newsletter-watcher/`) and `zotero_core.py` (from `zotero-add-mcp/`) beside
the sources. Secrets in `.env.enc` (SOPS+age): `ANTHROPIC_API_KEY`, `MAILGUN_WEBHOOK_SIGNING_KEY`, `ZOTERO_API_KEY`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. `sops-deploy.sh /volume1/docker/email-capture --build`.
The newsletter watcher got `capture_dispatch.py` and a dispatch in `do_POST` (backup `*.bak-20261103-pre-capture`). A capture
message the service cannot accept makes the watcher answer 502, so Mailgun retries.

## Tests
`python3 test_capture_core.py` (pure, runs anywhere) and `python3 test_capture_watcher.py` (handlers with fetch/LLM/Zotero
stubbed; needs the image's dependencies: run it in the built image with the directory mounted at /app).
