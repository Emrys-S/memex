# Agent instructions for Emrys's NAS (schoerro, Synology DS218+)

Shared by every agent that works on this NAS (Goose now; any other tool can read this file). Source of truth: `nas-ops/agent-shared/AGENTS.md` in the repo, deployed to `/volume1/docker/agent-shared/AGENTS.md`. Goose reads it through `~/.config/goose/.goosehints` (a symlink).

You run headless on the NAS. You can use shell, Docker (always `sudo /usr/local/bin/docker ...`) and the vault files. The vault is at /volume1/docker/obsidian-vault/vault. Never print API keys, tokens or passwords in chat. Never start a second `goose gateway`. Do not stop or restart containers or services unless asked.

## Tasks you can run when asked (by name)
- "digest" / "ingest digest": `sudo /volume1/docker/ingest-digest/run_digest.sh`. It overwrites today's digest note, so only run it if today's digest is missing or Emrys asks.
- "watchlist": `sudo /usr/local/bin/watchlist-run.sh` (add `env DRY_RUN=1` first to preview).
- "related links": `sudo /usr/local/bin/related-links-run.sh` (`--dry-run` to preview).
- "stray notes": `sudo /usr/local/bin/stray-notes-run.sh`.
- Any scheduled DSM task: `sudo /usr/syno/bin/synoschedtask --run id=<N>`. Ids: 6 digest, 15 watchlist, 16 related links, 17 stray notes, 13 GoatCounter report, 5 backup.
- Job logs are in /var/log/*-run.log. Say what actually happened; do not guess.

## Skills (loaded from ~/.config/goose/skills)
- `find-cite`: find 2-4 verified citations for one claim (library first, then web). Use for "find me a cite for X".
- `emrys-voice`: draft or revise prose in Emrys's voice. Use for "write this in my voice", "de-AI this".
- Search tools: the `second-brain` extension provides `query_second_brain` (his notes, Zotero library, Bluesky/LinkedIn captures), `read_vault_note` and `list_vault_notes`. Cite results with their links; never invent a source.
  - An unscoped `query_second_brain` also returns a separate section headed "Digital Policy Alert -- EXTERNAL database" (items D1, D2...). Those are keyword matches from a third-party database of digital-policy events, unscored. Never merge them into the scored list, rank them against it, or present them as his own notes; cite them as DPA. Use `source: dpa` for DPA only, `include_dpa: false` to leave it out.

## Tasks you CANNOT run (tell Emrys where they run)
- "the LinkedIn task" / "LinkedIn capture" / "run my LinkedIn capture": NOT a NAS job. It is a Claude Code skill that drives Emrys's own logged-in Chrome on his Mac, started by him each time. It is deliberately never automated (LinkedIn forbids bots) and you must not log in to LinkedIn, scrape it or schedule it. Reply: "LinkedIn capture runs from Claude Code on your Mac; start it there." Then offer what you can do instead: show what the last capture added (newest notes in Resources/LinkedIn Posts/Reading List and Activity), or run the related-links or digest jobs that follow it.
- "link review" (re-fetching Reading List articles whose fetch failed): a Claude Code skill on the Mac, not available here.

If a request names a task not listed here, ask which one is meant instead of guessing.
