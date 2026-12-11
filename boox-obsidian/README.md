# boox-obsidian: T: tasks <-> Obsidian task list <-> Marvin (built 2026-10-15)

The canonical `boox_to_obsidian.py` lives on the NAS (`/volume1/docker/boox-obsidian/`, baked into the
`boox-watcher` image); this folder keeps the tests and notes. Backups of the pre-change script and compose:
`boox_to_obsidian.py.bak-20261015-pre-tasks`, `docker-compose.yml.bak-20261015-pre-tasks`.

**What a `T:` task now does**
1. Creates a Marvin task (`addTask`; the response `_id` is kept).
2. Appends a Tasks-plugin line to `Projects/Tasks/Tasks.md`:
   `- [ ] text ([[YYYY-MM-DD]] · [[source note]]) [marvin:ID] ➕ YYYY-MM-DD`
   (links to that day's daily note, created if missing, and to the source note).
3. The source note keeps a plain `- 📌 text` bullet instead of a checkbox, so the daily "Open Tasks" query
   shows each task once. If the task list file is missing, the old `- [ ]` behaviour is used.
4. Idempotent: the same task text from the same source note is not captured twice (reprocessing no longer
   duplicates Marvin tasks either).

**Completion sync** (`sync_tasks()`, every `TASKS_SYNC_INTERVAL`=600 s, only for lines carrying `[marvin:ID]`)
- Ticked in Obsidian -> `markDone` in Marvin (once; state in `/data/tasks_sync.json`; gives up after 3 failures).
- Done in Marvin -> ticked in Obsidian with a `✅` date: **only if `MARVIN_FULL_TOKEN` is set**. The regular API
  token cannot read one task's state (`GET /api/doc` needs the Full Access Token), and the inbox listing drops a
  task whether it was completed, moved or deleted. Off by default (least privilege).
- Nothing else (text, due dates, priority) is synced.

**Mounts**: the container sees only `Projects/Tasks` of the vault for this (added 2026-10-15).
**Tests**: `docker run --rm -v $PWD/boox_to_obsidian.py:/app/boox_to_obsidian.py:ro -v $PWD/test_tasks.py:/app/test_tasks.py:ro -w /app boox-obsidian-boox-watcher python3 -m unittest -v test_tasks` (9 tests).
**To enable Marvin -> Obsidian**: `set-secret.sh /volume1/docker/boox-obsidian MARVIN_FULL_TOKEN` (Marvin Settings -> API -> Full Access Token), then redeploy with `sops-deploy.sh`.

# Duplicate-free imports (2026-12-11)

**Problem.** The vault's `Inbox/Boox notes/` held several copies of the same page (`Title.md`, `2026-06-28-Title.md`,
`2026-07-01-Title.md`, `Work-Title.md` ...). The output file name was derived from the title plus whatever naming
scheme was current, and nothing recorded which pages had been imported, so each scheme change re-imported
everything. Re-running OCR also changes a few words per page, so the copies are not byte-identical.

**Fix: `page_ledger.py`** (stdlib only, so the image needs no new dependency). It is not wired into
`boox_to_obsidian.py` yet, because that script lives only on the NAS. To wire it in:

1. Copy `page_ledger.py` next to `boox_to_obsidian.py` and bake it into the image (it must be in `/app`).
2. Where the script chooses a note's output path for a page, replace that choice with:
   ```python
   import page_ledger
   LEDGER = page_ledger.Ledger(os.environ.get("BOOX_PAGE_LEDGER", "/data/boox_pages.json"))  # /data persists
   plan = page_ledger.plan_page(LEDGER, VAULT_ROOT, proposed_path, title=title, transcription=text,
                                notebook_id=notebook_id, page_no=page_no, image_path=page_png,
                                inbox=Path(VAULT_ROOT) / "Inbox/Boox notes")
   if plan.action == "skip":
       log.info("skipping %s p%s: %s", title, page_no, plan.reason); continue
   # write/refresh the page in plan.path (for "update"/"adopt", replace that page's section rather than
   # appending it again), then:
   page_ledger.remember(LEDGER, VAULT_ROOT, plan, title=title, transcription=text,
                        notebook_id=notebook_id, page_no=page_no, image_path=page_png)
   LEDGER.save()
   ```
   `notebook_id` is the Boox notebook's ID from the export (the `.note` metadata / folder ID), not its title, so
   renaming a notebook keeps the key. Pass whatever stable ID the export offers; the image hash and text
   fingerprint still catch repeats if it is missing.
3. Gate the "new note" side effects (daily-note link, `T:` capture, `@mention` person notes) on
   `plan.action == "create"`, or keep relying on their own idempotency.

**How a page is matched.** In order: (1) skip if the transcription is empty, a "page is blank" reply, or only
`test` / `test N` (case-insensitive; a heading repeating the title is ignored); (2) ledger hit on notebook ID +
page number, page-image SHA-256, or normalised-text fingerprint -> update that note, wherever it is and whatever
it is called; (3) no ledger entry: an existing note in the inbox (subfolders included, `assets/` excluded) whose
title is the same once date and `Work-`/`Personal-` prefixes are stripped and whose text is >= 85% similar ->
adopt it (this is how notes written before the ledger are picked up, so turning it on does not add one more
copy); (4) the proposed file exists -> update it; (5) otherwise create it.

**Cleanup (dry run only).** `find_duplicates.py "<vault>/Inbox/Boox notes"` lists duplicate groups and test-only or
blank notes, and names the copy it would keep in each group: one that embeds the handwritten image, then the
newest by frontmatter `date`/`time`, then file mtime. It moves and deletes nothing; `--json` for a machine-readable
list. Run it on the NAS (or a copy of the folder) and review before deleting anything by hand.

**Tests**: `python3 -m unittest -v test_dedupe` (19 tests, stdlib only; no NAS or image needed).
