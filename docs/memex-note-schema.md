# Memex note-type schema and lint checker

Added 2026-11-09. The machine-readable source of truth is [`memex-lint/schema.json`](../memex-lint/schema.json); this page is the summary. The checker is [`memex-lint/memex_lint.py`](../memex-lint/memex_lint.py) (stdlib only, Python 3.8+, runs on the Mac, the NAS host or in a container; tests: `python3 -m unittest test_memex_lint` inside `memex-lint/`).

## Idea

A note is **managed** when it lives in a pipeline folder. Managed notes must carry the frontmatter their type needs, so retrieval (`query.py`, `recent_captures`, Dataview, the digest) can rely on it. Everything else (Projects, Personal, Apple notes, meeting notes, free Inbox) is free-form and is not checked. Folder decides the expected type, so a pipeline cannot silently drift.

## Managed types

| type | folder | required fields | notes |
|---|---|---|---|
| `link-post` | `Resources/{LinkedIn Posts,Bluesky,Email}/Reading List` | title, source, type, author, link, date, actions, tags, status | optional: related, post_url, date_precision, likes. `link` should be an article URL, not a bare domain. Body needs `## Archived content` or `## Summary`. LinkedIn authors must have a People note. |
| `activity-log` | `Resources/{LinkedIn Posts,Bluesky,Email}/Activity` | source, type, week | `week` equals the file name; `## ` headings unique within a file |
| `person` | `Resources/People` | title, type, tags | optional: aliases; title should match the file name |
| `digest` | `Resources/Ingest Digest` | source, type, date | |
| `boox-note` | `Inbox/Boox notes` (recursive) | title, source, type, date, tags, status | legacy: pipeline does not write `type` yet (W001) |
| `newsletter` | `Resources/Newsletters` | title, source, type, sender, date, tags, status | legacy: no `type` yet (W001) |
| `daily` | `Daily` | type, date | |
| `reference` | `Resources/Digital Acquis` | title, type, link, date | |

Allowed `status`: `inbox`, `reviewed`, `reference`, `archived`. Dates are `YYYY-MM-DD`. Hand-made or tool-made notes may use a **meta type** (dashboard, draft, review-queue, watchlist, wiki-index, voice-profile, lint-report, ...); only the name is checked so typos surface (W007).

## Rules

Errors (exit code 1): E001 no frontmatter in a managed folder, E002 type does not match the folder, E003 required field missing, E004 disallowed value, E005 invalid date, E006 duplicate heading in a file, E007 `week` does not match the file name, E008 unclosed frontmatter.
Warnings: W001 legacy missing type, W002 link is a bare domain, W003 no Archived/Summary section, W004 title differs from file name, W005 same link in several notes, W006 LinkedIn author has no People note, W007 unknown type, W008 empty list field.

## Usage

```bash
python3 memex-lint/memex_lint.py --vault "/Users/emrys/Obsidian Vault"             # summary
python3 memex-lint/memex_lint.py --vault ... --rule E003 --all                     # every finding of one rule
python3 memex-lint/memex_lint.py --vault ... --report "Review/Vault lint.md"       # also write a report note into the vault
```

## Findings on first run (2026-11-09, Mac vault)

Mostly historical: the Boox and newsletter pipelines never wrote `type` (72 legacy warnings), 33 stub notes (30 People stubs, 3 Boox idea folders) have no frontmatter, 41 Bluesky link-posts have no tags or summary, a handful of digest previews have a malformed `date`, and six Bluesky weekly logs repeat headings. The cheapest fixes are to make `boox_to_obsidian.py` and `newsletter_to_obsidian.py` write `type`, and to fix the `date` of the preview digests. Not yet done.
