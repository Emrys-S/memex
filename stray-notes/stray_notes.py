#!/usr/bin/env python3
"""stray_notes.py -- find loose notes in the vault root / Inbox and propose where they belong (v1 2026-11-11, v2 2026-12-10: folder routes and project names,
v3 2026-12-11: same-day groups and similar-notes suggestions).

Why: when Emrys opens Obsidian in a hurry he starts a fresh note (a person's name, Untitled) instead of finding the
persistent note. This scans the vault root and Inbox for such notes and writes proposals to Review/Stray notes.md, one
tick-box line each. Nothing is changed until a line is ticked; then --apply-ticked acts on it:

  append   a person-style note -> appended under a dated `###` heading in the target People note (created if missing).
           The target is the wikilink after the arrow and can be edited before ticking. The original is moved to
           Archive/Stray notes/ (never deleted) and the appended block links to it.
  archive  an empty Untitled note or a Syncthing conflict copy -> moved to Archive/Stray notes/.
  move     (v2) any other loose note whose title matches a rule in ROUTES -> moved to the folder after the arrow (editable
           before ticking). Meeting-type notes get the `YYYY-MM-DD Title` name of Resources/Meeting Notes. A note is never
           renamed if another note links to it by its old name: it is moved under its old name and the output says so.

If no rule matches, a title word that names an existing folder under Projects/ (an acronym or project name) proposes that
folder (v2.1). Generic folder names (GENERIC_PROJECT_DIRS) never match, and a name shared by two folders is skipped.

Notes still without a proposal then get two more chances (v3):
  same day   loose notes created on the same day are shown together with that day's calendar events (the block
             calendar-people writes into Daily/YYYY-MM-DD.md). If the day has exactly one event, each unplaced note of
             the group whose own title or text shares a word with that event's title is proposed for
             `Resources/Meeting Notes/<day> <event>/`. (A day's only calendar entry is often not the event the notes
             came from, so the shared word is required.)
  similar    stray_suggest.py (run first, in the indexer image) writes DATA/suggestions.json: for each unplaced note,
             the folder where its most similar filed notes live. Read here; a suggestion is dropped if the note has
             changed since, or the file is more than SUGGESTIONS_MAX_AGE_DAYS old.

Notes that look like credentials or ID details (SENSITIVE_RE) are never proposed for a move: they are listed in their own
section so they can go to the password manager and be deleted by hand.

Usage (stdlib only, Python 3.8+):
  python3 stray_notes.py --vault "/Users/emrys/Obsidian Vault" --scan [--dry-run]
  python3 stray_notes.py --vault "/Users/emrys/Obsidian Vault" --apply-ticked
"""
import argparse
import collections
import datetime
import os
import re
import shutil
import sys
import time
import unicodedata

REVIEW_REL = "Review/Stray notes.md"
ARCHIVE_REL = "Archive/Stray notes"
SCOPES = ("", "Inbox")
SYSTEM_PREFIXES = ("To Do", "Dashboard", "Dates", "Core work apps")
NONNAME = {w.lower() for w in """notes note summary meeting meetings concept concepts admin domestic climate governance platform video
speaking backup linking post reflection europe msc dpi dashboard intro brussels conference marvin keyboard additional refs lines
emrys visa service core work apps team pillar talking points ai digital hub safety summit un unu undp oecd eu draft plan ideas idea
agenda questions q&a qa todo untitled test new untitled list review weekly daily monthly project projects programme program
dinner lunch breakfast party christmas thanksgiving birthday holiday trip shopping groceries finances lights buy get mission
missions dpr pr embassy consulate delegation ministry""".split()}

# v2: where non-person loose notes go. First match on the title wins; edit freely. kind "meeting" renames the note to
# "YYYY-MM-DD Title" (the Resources/Meeting Notes convention); kind "move" keeps the name.
ROUTES = [
    (r"\b(dinner|lunch|thanksgiving|christmas|birthday|holiday|groceries|shopping|things to buy|to get|finances?|domestic|household|nanny)\b",
     "Personal", "move", "personal / household"),
    (r"\bdashboard\b", "Projects/Tasks", "move", "task view"),
    (r"\b(keyboard|shortcuts|work apps)\b", "Projects/Second Brain", "move", "tools and setup"),
    (r"\bpillar\b", "Projects/UNU/Pillar", "move", "UNU pillar material"),
    (r"(\bspeaking notes|\btalking points|\bbackup notes|\bq&a\b|^lines on\b|\bvideo (notes|script)\b)", "Projects/UNU/Talks", "move", "talk / speaking notes"),
    (r"\b(concept notes?|platform|ideas?)\b", "Projects/Project Ideas", "move", "project idea"),
    (r"\b(refs|references|draft|brief|op-ed|blog|outline)\b", "Projects/Writing", "move", "writing material"),
    (r"(\b(meeting|mission|dpr|embassy|consulate|delegation|conference|roundtable|workshop)\b|^[A-Z][a-z]+(ians|eans)$)",
     "Resources/Meeting Notes", "meeting", "meeting note"),
]
# Folder names under Projects/ that describe a kind of material, not a project: never used as a project match.
GENERIC_PROJECT_DIRS = {"writing", "previous versions", "project ideas", "ideas", "tasks", "second brain", "assignments", "ai",
                        "talks", "pillar", "templates", "archive", "drafts", "notes"}

# Title always checked; body only for short notes, where a stray keyword is unlikely to be about policy rather than an ID.
SENSITIVE_RE = re.compile(r"\b(passport|visa|maiden name|maidan name|security questions?|password|passcode|pin code|expiry date|"
                          r"issuing post|iban|sort code|account number|routing number)\b", re.I)
SENSITIVE_BODY_MAX = 1000


def nfc(s):
    return unicodedata.normalize("NFC", s)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", nfc(s).lower())


def strip_fm(text):
    return re.sub(r"\A---[ \t]*\n.*?\n---[ \t]*(?:\n|$)", "", text, flags=re.S)


def base_title(filename):
    """'Uma Kalkar 1.md' -> 'Uma Kalkar'; conflict suffix removed."""
    t = filename[:-3] if filename.endswith(".md") else filename
    t = re.sub(r"\.sync-conflict-[0-9A-Z-]+$", "", t)
    return re.sub(r"\s+\d{1,2}$", "", t).strip()   # 'Name 2' duplicates only; a year ('Supper 2025') is kept


def person_like(title, size):
    toks = title.split()
    if not 1 <= len(toks) <= 3 or size > 3000:
        return False
    for t in toks:
        if not re.fullmatch(r"[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]+", t) or t.lower() in NONNAME:
            return False
        if len(t) >= 2 and t.isupper():           # ABC, XYZ: an organisation, not a person
            return False
    if len(toks) == 1 and re.search(r"(ians|eans)$", toks[0]):   # 'Freedonians': a group
        return False
    return True


def route(title):
    """First ROUTES rule matching the title -> (folder, kind, why), else None."""
    for pat, folder, kind, why in ROUTES:
        if re.search(pat, title, re.I):
            return folder, kind, why
    return None


def project_index(vault):
    """{folder name: [vault-relative folder, ...]} for every folder under Projects/ except generic ones."""
    out = {}
    base = os.path.join(vault, "Projects")
    for root, dirs, _files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for d in dirs:
            if d.lower() not in GENERIC_PROJECT_DIRS:
                out.setdefault(nfc(d), []).append(os.path.relpath(os.path.join(root, d), vault))
    return out


def project_match(title, pidx):
    """Folder whose name appears in the title as whole words -> (folder, name), else None. All-caps names (TUA)
    match case-sensitively so 'Situation' never hits TUA; the longest matching name wins; a name that is not unique,
    or a tie between different names, gives no match."""
    hits = []
    for name, folders in pidx.items():
        pat = r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(name)
        if re.search(pat, title, 0 if name.isupper() else re.I):
            hits.append((len(name), name, folders))
    if not hits:
        return None
    hits.sort(reverse=True)
    if len(hits) > 1 and hits[1][0] == hits[0][0]:
        return None
    _, name, folders = hits[0]
    return (folders[0], name) if len(folders) == 1 else None


def sensitive(title, body, size):
    return bool(SENSITIVE_RE.search(title) or (size <= SENSITIVE_BODY_MAX and SENSITIVE_RE.search(body)))


def people_index(vault):
    pdir = os.path.join(vault, "Resources", "People")
    idx, first = {}, {}
    if os.path.isdir(pdir):
        for f in os.listdir(pdir):
            if f.endswith(".md"):
                name = nfc(f[:-3])
                idx[norm(name)] = name
                first.setdefault(norm(name.split()[0]), []).append(name)
    return idx, first


def created_date(path, first_seen=None):
    """Best estimate of when a note was created. Syncthing keeps mtime but not creation time, so the NAS job also records
    the day it first saw each note (`first_seen`, {rel: iso date}) and the earliest of the three wins."""
    st = os.stat(path)
    t = getattr(st, "st_birthtime", None) or st.st_mtime
    d = datetime.date.fromtimestamp(min(t, st.st_mtime))
    if first_seen:
        try:
            d = min(d, datetime.date.fromisoformat(first_seen))
        except ValueError:
            pass
    return d


def scan(vault, min_age_hours=6, now=None, first_seen=None):
    """Return a list of proposal dicts {action, file, rel, target, note, size, date}."""
    now = now or time.time()
    idx, first = people_index(vault)
    pidx = project_index(vault)
    out, other, secret = [], [], []
    originals = {}
    for scope in SCOPES:
        d = os.path.join(vault, scope)
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".md") and os.path.isfile(os.path.join(d, f)):
                    originals[(scope, nfc(f))] = os.path.join(d, f)
    for (scope, f), p in sorted(originals.items(), key=lambda kv: kv[0][1]):
        rel = os.path.join(scope, f) if scope else f
        st = os.stat(p)
        if first_seen is not None:
            first_seen.setdefault(rel, datetime.date.today().isoformat())
        if now - st.st_mtime < min_age_hours * 3600:
            continue
        text = open(p, encoding="utf-8", errors="replace").read()
        if text.startswith("---") or f.startswith(SYSTEM_PREFIXES):
            continue
        body = strip_fm(text).strip()
        prop = {"file": f, "rel": rel, "size": st.st_size, "date": created_date(p, (first_seen or {}).get(rel)).isoformat()}
        if ".sync-conflict-" in f:
            orig_name = re.sub(r"\.sync-conflict-[0-9A-Z-]+(\.md)$", r"\1", f)
            op = originals.get((scope, nfc(orig_name)))
            same = bool(op) and open(op, encoding="utf-8", errors="replace").read().strip() == text.strip()
            prop.update(action="archive", note="conflict copy of [[%s]]: %s" % (orig_name[:-3], "identical, safe to archive" if same else "DIFFERS from the original, merge by hand first"))
            out.append(prop)
        elif not body:
            prop.update(action="archive", note="empty note")
            out.append(prop)
        else:
            title = base_title(f)
            r = route(title)
            if not r:
                pm = project_match(title, pidx)
                if pm:
                    r = (pm[0], "move", "title names project folder %s" % pm[1])
            if sensitive(title, body, st.st_size):
                prop.update(action="sensitive")
                secret.append(prop)
            elif r:
                folder, kind, why = r
                name = f[:-3]
                if kind == "meeting" and not re.match(r"\d{4}-\d{2}-\d{2} ", name):
                    name = "%s %s" % (prop["date"], name)
                prop.update(action="move", target="%s/%s" % (folder, name), note=why)
                out.append(prop)
            elif person_like(title, st.st_size):
                if norm(title) in idx:
                    target, why = idx[norm(title)], "existing person note"
                else:
                    cands = first.get(norm(title.split()[0]), []) if len(title.split()) == 1 else []
                    if len(cands) == 1:
                        target, why = cands[0], "first-name match, check it is the right person"
                    elif len(cands) > 1:
                        target, why = title, "new person note (first name also matches %s)" % ", ".join(cands[:3])
                    else:
                        target, why = title, "new person note"
                prop.update(action="append", target=target, note=why)
                out.append(prop)
            else:
                other.append(prop)
    return out, other, secret


DAILY_DIR = "Daily"
SUGGESTIONS_FILE = "suggestions.json"
SUGGESTIONS_MAX_AGE_DAYS = 7
SAME_DAY_MAX = 6      # a bigger same-day group is a bulk import / restore / fresh copy, not one working session


def calendar_events(vault, day):
    """Event titles (times dropped) from the block calendar-people writes into Daily/<day>.md."""
    try:
        text = open(os.path.join(vault, DAILY_DIR, day + ".md"), encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    m = re.search(r"<!--cal-start-->(.*?)<!--cal-end-->", text, re.S)
    out = []
    for line in (m.group(1).splitlines() if m else []):
        line = line.strip()
        if line.startswith("- "):
            t = re.sub(r"^\d{1,2}:\d{2}\s+", "", line[2:])
            t = re.sub(r"\s+[—–-]+\s+\[\[.*$", "", t).strip()      # calendar-people's " — [[person]]" suffix
            if t:
                out.append(t)
    return out


EVENT_STOPWORDS = {"the", "and", "with", "for", "from", "meeting", "call", "sync", "catch", "chat", "lunch", "coffee", "dinner",
                   "breakfast", "invitation", "accepted", "updated", "fwd", "re", "fw", "online", "zoom", "teams", "via"}


def event_words(event):
    """Words of an event title that can tie a note to it: 3+ characters, not filler, not the owner's own names
    (SELF_NAMES, as for calendar-people)."""
    own = {w.lower() for w in re.findall(r"\w+", os.environ.get("SELF_NAMES", ""))}
    return {w for w in re.findall(r"\w+", event.lower()) if len(w) >= 3 and w not in EVENT_STOPWORDS and w not in own}


def mentions(vault, p, words):
    try:
        text = open(os.path.join(vault, p["rel"]), encoding="utf-8", errors="replace").read()
    except OSError:
        text = ""
    return bool(words & set(re.findall(r"\w+", (p["file"][:-3] + " " + strip_fm(text)).lower())))


def event_folder_name(day, event):
    """'RE: Data / AI roundtable?' -> '2026-10-09 Data AI roundtable', safe as a folder name."""
    e = re.sub(r"^(?:(?:re|fw|fwd)\s*:\s*)+", "", event, flags=re.I)
    e = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", e)
    e = re.sub(r"\s+", " ", e).strip()[:80].strip()
    return "%s %s" % (day, e) if e else day


def same_day(vault, props, other):
    """Group loose notes (not archive candidates) by created date. An unplaced note sharing its day with another loose
    note is proposed for that day's calendar event if the day has exactly one and the note mentions it; otherwise it
    gets a `hint` naming the other notes and the day's events. Moves proposed notes from `other` to `props`."""
    days = collections.defaultdict(list)
    for p in [p for p in props if p["action"] != "archive"] + other:
        days[p["date"]].append(p)
    keep = []
    for p in other:
        group = days[p["date"]]
        if not 2 <= len(group) <= SAME_DAY_MAX:
            keep.append(p)
            continue
        events = calendar_events(vault, p["date"])
        mates = ", ".join("[[%s]]" % q["file"][:-3] for q in group if q is not p)   # at most SAME_DAY_MAX - 1
        if len(events) == 1 and mentions(vault, p, event_words(events[0])):
            p.update(action="move", target="Resources/Meeting Notes/%s/%s" % (event_folder_name(p["date"], events[0]), p["file"][:-3]),
                     note="created the same day as %s; calendar that day: %s" % (mates, events[0]))
            props.append(p)
        else:
            p["hint"] = "same day as %s%s" % (mates, "; calendar: " + "; ".join(events) if events else "")
            keep.append(p)
    other[:] = keep


def load_suggestions(data_dir, vault, now=None):
    """{rel: suggestion} from stray_suggest.py's file, keeping only fresh entries for notes unchanged since."""
    import json
    try:
        d = json.load(open(os.path.join(data_dir, SUGGESTIONS_FILE), encoding="utf-8"))
        gen = datetime.datetime.fromisoformat(d["generated"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if ((now or datetime.datetime.now()) - gen).days > SUGGESTIONS_MAX_AGE_DAYS:
        return {}
    out = {}
    for rel, sg in (d.get("suggestions") or {}).items():
        try:
            if int(os.stat(os.path.join(vault, rel)).st_mtime) == sg.get("mtime") and sg.get("folder"):
                out[rel] = sg
        except OSError:
            pass
    return out


def apply_suggestions(props, other, sugg):
    """Turn a similar-notes suggestion into a move proposal for each still-unplaced note that has one."""
    keep = []
    for p in other:
        sg = sugg.get(p["rel"])
        if not sg:
            keep.append(p)
            continue
        nbs = ", ".join("[[%s]]" % (n[:-3] if n.endswith(".md") else n) for n, _ in sg.get("neighbours", [])[:3])
        p.update(action="move", target="%s/%s" % (sg["folder"], p["file"][:-3]),
                 note="similar notes are filed here: best match %.2f, %d of %d votes: %s" % (
                     sg["best"], sg["votes"], sg["voters"], nbs))
        props.append(p)
    other[:] = keep


def place_unplaced(vault, props, other, data_dir=None):
    """The v3 passes, in order: same-day groups, then similar-notes suggestions."""
    same_day(vault, props, other)
    if data_dir:
        apply_suggestions(props, other, load_suggestions(data_dir, vault))


def render_review(props, other, secret=()):
    lines = ["---", "type: review-queue", "tags:", "  - stray-notes", "---", "", "# Stray notes to file", "",
             "Loose notes in the vault root or Inbox and where I think they belong. Tick a line to act on it; for **append** lines you can "
             "edit the wikilink after the arrow to point at a different person note before ticking. Run `python3 stray-notes/stray_notes.py "
             "--vault \"/Users/emrys/Obsidian Vault\" --apply-ticked` afterwards. Originals are moved to `Archive/Stray notes/`, never deleted.", ""]
    for action, title in (("append", "File into a person note"), ("move", "Move to a folder"), ("archive", "Archive (empty or duplicate)")):
        rows = [p for p in props if p["action"] == action]
        if not rows:
            continue
        lines += ["## %s" % title, ""]
        for p in sorted(rows, key=lambda p: p["date"], reverse=True):
            name = p["file"][:-3]
            if action == "move":
                lines.append("- [ ] **move** [[%s]] → `%s` (%s, %s, %d bytes) <!--stray|move|%s-->" % (name, p["target"], p["note"], p["date"], p["size"], p["rel"]))
            elif action == "append":
                lines.append("- [ ] **append** [[%s]] → [[Resources/People/%s]] (%s, %s, %d bytes) <!--stray|append|%s-->" % (name, p["target"], p["note"], p["date"], p["size"], p["rel"]))
            else:
                lines.append("- [ ] **archive** [[%s]] (%s, %s) <!--stray|archive|%s-->" % (name, p["note"], p["date"], p["rel"]))
        lines.append("")
    if secret:
        lines += ["## Move to your password manager", "",
                  "These look like credentials or ID details. The script never moves them: copy what you need into your password "
                  "manager, then delete the note by hand.", ""]
        for p in sorted(secret, key=lambda p: p["date"], reverse=True):
            lines.append("- [[%s]] (%s)" % (p["file"][:-3], p["date"]))
        lines.append("")
    if other:
        lines += ["## Other loose notes (no proposal yet)", "",
                  "No rule, project name, same-day group or similar-notes vote placed these, so I have no destination for them. Listed so you can see them; ticking does nothing.", ""]
        for p in sorted(other, key=lambda p: p["date"], reverse=True):
            lines.append("- [[%s]] (%s, %d bytes%s)" % (p["file"][:-3], p["date"], p["size"], "; " + p["hint"] if p.get("hint") else ""))
        lines.append("")
    return "\n".join(lines) + "\n"


def merge_review(old_text, new_text):
    """Keep the user's version (an edited target, say) of any proposal line that is still proposed; everything else is
    taken from the fresh render."""
    key = re.compile(r"<!--stray\|(?:append|archive|move)\|(.*?)-->")
    old = {}
    for line in (old_text or "").split("\n"):
        m = key.search(line)
        if m and line.startswith("- [ ]"):
            old[m.group(1)] = line
    out = []
    for line in new_text.split("\n"):
        m = key.search(line)
        out.append(old.get(m.group(1), line) if m else line)
    return "\n".join(out)


def unique_dest(dirpath, name):
    os.makedirs(dirpath, exist_ok=True)
    dest = os.path.join(dirpath, name)
    stem, ext = os.path.splitext(name)
    n = 2
    while os.path.exists(dest):
        dest = os.path.join(dirpath, "%s (%d)%s" % (stem, n, ext))
        n += 1
    return dest


PERSON_TEMPLATE = '---\ntitle: "{name}"\ntype: person\ntags:\n  - person\n---\n\n# {name}\n\n## Profile\n\n## Notes\n'


def inbound_links(vault, name, skip_rel=REVIEW_REL):
    """Vault-relative paths of notes that link to [[name]] (bare, aliased or with a heading). Skips the review note, which
    links to every stray, and Obsidian's own folders."""
    pat = re.compile(r"\[\[%s(?:[|#\]])" % re.escape(name))
    hits = []
    for root, dirs, files in os.walk(vault):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f.endswith(".md"):
                p = os.path.join(root, f)
                r = os.path.relpath(p, vault)
                if r != skip_rel and pat.search(open(p, encoding="utf-8", errors="replace").read()):
                    hits.append(r)
    return hits


def apply_move(vault, rel, target):
    src = os.path.join(vault, rel)
    target = target.strip().strip("/")
    if target.endswith(".md"):
        target = target[:-3]
    dest = os.path.normpath(os.path.join(vault, target + ".md"))
    if os.path.isabs(target) or not dest.startswith(os.path.normpath(vault) + os.sep):
        return "refused: %s -> %s is outside the vault" % (rel, target)
    old, new = os.path.basename(src)[:-3], os.path.basename(dest)[:-3]
    note = ""
    if new != old:
        linked = inbound_links(vault, old)
        if linked:
            dest = os.path.join(os.path.dirname(dest), old + ".md")
            note = " (kept the name: linked from %s)" % ", ".join(linked[:3])
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest):
        if open(dest, encoding="utf-8", errors="replace").read().strip():
            dest = unique_dest(os.path.dirname(dest), os.path.basename(dest))
        else:
            os.remove(dest)                          # an empty stub, e.g. made by clicking the link
    shutil.move(src, dest)
    return "moved %s -> %s%s" % (rel, os.path.relpath(dest, vault), note)


def apply_one(vault, action, rel, target_name, first_seen=None):
    src = os.path.join(vault, rel)
    if not os.path.isfile(src):
        return "missing: %s" % rel
    if action == "move":
        return apply_move(vault, rel, target_name)
    arch_dir = os.path.join(vault, ARCHIVE_REL)
    if action == "archive":
        shutil.move(src, unique_dest(arch_dir, os.path.basename(src)))
        return "archived %s" % rel
    text = open(src, encoding="utf-8", errors="replace").read()
    body = strip_fm(text).strip()
    date = created_date(src, (first_seen or {}).get(rel)).isoformat()
    tp = os.path.join(vault, "Resources", "People", target_name + ".md")
    created = not os.path.exists(tp)
    if created:
        open(tp, "w", encoding="utf-8").write(PERSON_TEMPLATE.format(name=target_name))
    arch = unique_dest(arch_dir, os.path.basename(src))
    arch_link = os.path.relpath(arch, vault)[:-3]
    block = "\n### %s — meeting note (filed from [[%s]])\n\n%s\n" % (date, arch_link, body)
    cur = open(tp, encoding="utf-8").read()
    if not cur.endswith("\n"):
        cur += "\n"
    open(tp, "w", encoding="utf-8").write(cur + block)
    shutil.move(src, arch)
    return "%s %s -> %s%s" % ("appended", rel, target_name, " (new person note)" if created else "")


def apply_ticked(vault, review_rel=REVIEW_REL, first_seen=None):
    p = os.path.join(vault, review_rel)
    text = open(p, encoding="utf-8").read()
    done = []
    out = []
    for line in text.split("\n"):
        m = re.match(r"^- \[[xX]\] \*\*(append|archive|move)\*\* \[\[([^\]]+)\]\](?: → (?:\[\[Resources/People/([^\]]+)\]\]|`([^`]+)`))?.*<!--stray\|(?:append|archive|move)\|(.*?)-->", line)
        if m:
            action, _name, person, folder, rel = m.groups()
            target = folder if action == "move" else person
            res = apply_one(vault, action, rel, target, first_seen)
            done.append(res)
            line = line.replace("- [x]", "- [x] (done)", 1).replace("- [X]", "- [x] (done)", 1)
        out.append(line)
    if done:
        open(p, "w", encoding="utf-8").write("\n".join(out))
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", required=True)
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--apply-ticked", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-age-hours", type=float, default=6)
    ap.add_argument("--data", help="directory for state.json (first-seen dates) and suggestions.json; required for --job")
    ap.add_argument("--job", action="store_true", help="daily NAS job: apply ticked lines, rescan, refresh the review note")
    a = ap.parse_args()
    rp = os.path.join(a.vault, REVIEW_REL)
    state, state_path = {"first_seen": {}}, None
    if a.data:
        import json
        os.makedirs(a.data, exist_ok=True)
        state_path = os.path.join(a.data, "state.json")
        try:
            state = json.load(open(state_path, encoding="utf-8"))
        except (OSError, ValueError):
            pass
        state.setdefault("first_seen", {})
    fs = state["first_seen"]
    if a.job:
        applied = apply_ticked(a.vault, first_seen=fs) if os.path.exists(rp) else []
        for r in applied:
            print(r)
        props, other, secret = scan(a.vault, a.min_age_hours, first_seen=fs)
        place_unplaced(a.vault, props, other, a.data)
        old = open(rp, encoding="utf-8").read() if os.path.exists(rp) else ""
        new = merge_review(old, render_review(props, other, secret))
        changed = new != old
        if changed and not a.dry_run:
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            open(rp, "w", encoding="utf-8").write(new)
        for k in [k for k in fs if not os.path.exists(os.path.join(a.vault, k))]:
            del fs[k]
        if state_path and not a.dry_run:
            import json
            json.dump(state, open(state_path, "w", encoding="utf-8"), indent=1)
        print("stray-notes job: %d applied, %d proposal(s), %d other loose note(s), review note %s%s" % (
            len(applied), len(props), len(other), "updated" if changed and not a.dry_run else "unchanged", " (dry run)" if a.dry_run else ""))
        return 0
    if a.apply_ticked and os.path.exists(rp):
        for r in apply_ticked(a.vault, first_seen=fs):
            print(r)
    if a.scan:
        props, other, secret = scan(a.vault, a.min_age_hours, first_seen=fs)
        place_unplaced(a.vault, props, other, a.data)
        text = render_review(props, other, secret)
        if a.dry_run:
            print(text)
        else:
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            open(rp, "w", encoding="utf-8").write(text)
            print("wrote %s: %d proposal(s), %d other loose note(s)" % (REVIEW_REL, len(props), len(other)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
