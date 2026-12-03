# newsletter-watcher: registry (2026-10-16)

The watcher itself (`newsletter_to_obsidian.py`) runs on the NAS at `/volume1/docker/newsletter-watcher/`: a Mailgun
inbound-route webhook (`*@ingest.<domain>`) that writes one note per newsletter into the vault's `Resources/Newsletters`.
This folder keeps the pure, dependency-free registry module and its tests.

**Problem**: newsletters arrive as *forwards*, so the mail's sender is whoever forwarded it. Nothing recorded who the
publishers are, which platform sends them, or where their subscription links are, so there was no way to move them to
their own dedicated address (`<publication>@ingest.<domain>`, no forwarding needed).

**`newsletter_registry.py`**
- `analyse()` recovers the original sender from a forwarded header block (Gmail, Apple Mail, Outlook; plain or HTML-only),
  the unsubscribe / manage-preferences links (anchors, plain-text lines, `List-Unsubscribe`), and the sending platform.
  A forward whose header block cannot be parsed is *not* guessed at.
- `observe()` / `render_registry()` keep a registry (`/data/registry.json` on the NAS) and render a note,
  `Review/Newsletter registry.md`: publication, sender, platform, forwarded/direct counts, the proposed dedicated address,
  and how easily it can be moved (simple signup form vs tied to an account).
- Subscription links carry a per-subscriber token, so the note shows link **hosts only**; full links stay in the JSON.

**In the watcher**: new notes get `publication` and `forwarded_by` in the frontmatter and `sender` is the publisher, not
the forwarder; the link filter uses the publisher's domain. Registry updates are best effort and never block a note.

**Never fetch subscription links** (found by the 2026-10-16 live test): the watcher fetches each issue's "substantive" links to
archive them, and its filter only excluded the exact word "unsubscribe", so "Manage your preferences" and similar were
fetched with a plain GET, which on a tokenised link can unsubscribe the reader. `is_admin_link()` now recognises
unsubscribe / opt-out / manage-or-update preferences / email settings links (by URL or anchor text) and the watcher skips
them; ordinary articles ("How to manage AI risk") are not caught.

**Live test** (2026-10-16): two messages sent through the real path (Proton -> Mailgun -> public Funnel -> watcher): a direct
newsletter and a Gmail-style forward from a fictional publisher. Both became notes within ~10 s; the forward's publisher,
`forwarded_by` and registry row were recovered correctly; tokens stayed out of the vault note. Test notes and rows were removed.

**Tests**: `python3 -m unittest test_newsletter_registry` (14 tests, fictional publishers).
Backups on the NAS: `newsletter_to_obsidian.py.bak-20261016-pre-registry`, `Dockerfile.bak-...`, `docker-compose.yml.bak-...`.

## Confirmation relay (2026-11-26)

`confirmation.py` runs before the newsletter route. A short mail that looks like a subscription / sign-in / forwarding
confirmation and carries a code or link is sent to Telegram (link previews off) and saved under `data/confirmations/`
(mode 600). No link in it is requested and no note is written. Confirm-style links are also excluded from article
fetching in all other mail. Needs `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Tests: `python3 -m unittest
test_confirmation`. Samples are modelled on the services' wording, so check the first real ones. Rollback: the
`*.bak-20261126-pre-confirm` files on the NAS. `docker-compose build` may end in BuildKit `DeadlineExceeded` after the
image is already tagged; verify the image contents, then run `sops-deploy.sh` without `--build`.

## Link-fetch guard (2026-12-02)

The inbound address is public, so a link in a message can point at an internal address. `safe_fetch.py` is used for every article fetch: http(s) only; every address the host resolves to must be public (private, loopback, link-local, reserved, multicast, unspecified and the tailnet range 100.64.0.0/10 are refused, so sibling containers and the NAS itself are unreachable); redirects are followed by hand and each hop is re-checked; the body is capped at 5 MB. Tests: `python -m unittest test_safe_fetch` (needs `requests`). Known limit: the name is resolved once by the guard and again by `requests`, so DNS rebinding is not closed (needs connection pinning).
