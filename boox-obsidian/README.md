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

## Page-level dedupe (2026-12-12)

**Why notes were imported more than once.** The importer kept its state per PDF path. The tablet exports a
renamed notebook as a new PDF (new path, new md5, new PDF `/ID`) and leaves the old one on Drive, and it reuses
default names (`Notepad2`) for unrelated notebooks. Each new path looked like a new notebook and was OCR'd in full.
State resets combined with naming-scheme changes did the same on a larger scale. Moving a note out of the inbox
did not by itself cause a re-import.

**What it does now.** `/data/page_index.json` records every imported page by the sha256 of its rendered pixels,
which stay identical across re-exports. Rules:
- A page whose hash is known is never OCR'd or written again, whatever the notebook is now called.
- A PDF whose pages are all known is recorded and skipped (renames, re-exports, naming-scheme changes).
- New pages in a known notebook (matched by path, or by page 1 after a rename) are appended to its note if that
  note is still in `Inbox/Boox notes` (any subfolder) or is a person note; otherwise only the new pages go to a new
  note, with a warning in the log.
- A default-named notebook whose page 1 is new and shares no page with the old one is a different notebook.
  Handwriting added to an existing page is not re-read (as before).
- A note that is already there is never overwritten: new content goes to a note with a dated name.
- State files are written atomically. If the index is missing at startup it is rebuilt from `processed.json`
  before anything is scanned.

**Maintenance modes** (no OCR, no API calls, nothing written to the vault), run with the watcher stopped:
```
docker-compose run --rm --no-deps -T boox-watcher python3 boox_to_obsidian.py --seed      # build the index from processed.json
docker-compose run --rm --no-deps -T boox-watcher python3 boox_to_obsidian.py --dry-run   # list pages that WOULD be OCR'd
```
`--seed` refuses to overwrite an existing index without `--force`.

**Tests**: copy the test files next to the script on the NAS, then
`docker run --rm -v $PWD/boox_to_obsidian.py:/app/boox_to_obsidian.py:ro -v $PWD/test_tasks.py:/app/test_tasks.py:ro -v $PWD/test_dedupe.py:/app/test_dedupe.py:ro -v $PWD/test_headings.py:/app/test_headings.py:ro -w /app boox-obsidian-boox-watcher python3 -m unittest test_tasks test_dedupe test_headings`
(27 tests: 9 tasks, 11 dedupe, 7 headings). Tests use made-up notebook titles and names only.
**To enable Marvin -> Obsidian**: `set-secret.sh /volume1/docker/boox-obsidian MARVIN_FULL_TOKEN` (Marvin Settings -> API -> Full Access Token), then redeploy with `sops-deploy.sh`.
