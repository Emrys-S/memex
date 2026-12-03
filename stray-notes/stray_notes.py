#!/usr/bin/env python3
"""stray_notes.py -- find loose notes in the vault root / Inbox and propose where they belong (v1, 2026-11-11).

Why: when Emrys opens Obsidian in a hurry he starts a fresh note (a person's name, Untitled) instead of finding the
persistent note. This scans the vault root and Inbox for such notes and writes proposals to Review/Stray notes.md, one
tick-box line each. Nothing is changed until a line is ticked; then --apply-ticked acts on it:

  append   a person-style note -> appended under a dated `###` heading in the target People note (created if missing).
           The target is the wikilink after the arrow and can be edited before ticking. The original is moved to
           Archive/Stray notes/ (never deleted) and the appended block links to it.
  archive  an empty Untitled note or a Syncthing conflict copy -> moved to Archive/Stray notes/.

Usage (stdlib only, Python 3.8+):
  python3 stray_notes.py --vault "/Users/emrys/Obsidian Vault" --scan [--dry-run]
  python3 stray_notes.py --vault "/Users/emrys/Obsidian Vault" --apply-ticked
"""
import argparse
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
agenda questions q&a qa todo untitled test new untitled list review weekly daily monthly project projects programme program""".split()}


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
    return re.sub(r"\s+\d+$", "", t).strip()


def person_like(title, size):
    toks = title.split()
    if not 1 <= len(toks) <= 3 or size > 3000:
        return False
    for t in toks:
        if not re.fullmatch(r"[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]+", t) or t.lower() in NONNAME:
            return False
    return True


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
    out, other = [], []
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
            if person_like(title, st.st_size):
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
    return out, other


def render_review(props, other):
    lines = ["---", "type: review-queue", "tags:", "  - stray-notes", "---", "", "# Stray notes to file", "",
             "Loose notes in the vault root or Inbox and where I think they belong. Tick a line to act on it; for **append** lines you can "
             "edit the wikilink after the arrow to point at a different person note before ticking. Run `python3 stray-notes/stray_notes.py "
             "--vault \"/Users/emrys/Obsidian Vault\" --apply-ticked` afterwards. Originals are moved to `Archive/Stray notes/`, never deleted.", ""]
    for action, title in (("append", "File into a person note"), ("archive", "Archive (empty or duplicate)")):
        rows = [p for p in props if p["action"] == action]
        if not rows:
            continue
        lines += ["## %s" % title, ""]
        for p in sorted(rows, key=lambda p: p["date"], reverse=True):
            name = p["file"][:-3]
            if action == "append":
                lines.append("- [ ] **append** [[%s]] → [[Resources/People/%s]] (%s, %s, %d bytes) <!--stray|append|%s-->" % (name, p["target"], p["note"], p["date"], p["size"], p["rel"]))
            else:
                lines.append("- [ ] **archive** [[%s]] (%s, %s) <!--stray|archive|%s-->" % (name, p["note"], p["date"], p["rel"]))
        lines.append("")
    if other:
        lines += ["## Other loose notes (no proposal yet)", "",
                  "These are not person-style notes, so I have no destination for them. Listed so you can see them; ticking does nothing.", ""]
        for p in sorted(other, key=lambda p: p["date"], reverse=True):
            lines.append("- [[%s]] (%s, %d bytes)" % (p["file"][:-3], p["date"], p["size"]))
        lines.append("")
    return "\n".join(lines) + "\n"


def merge_review(old_text, new_text):
    """Keep the user's version (an edited target, say) of any proposal line that is still proposed; everything else is
    taken from the fresh render."""
    key = re.compile(r"<!--stray\|(?:append|archive)\|(.*?)-->")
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


def apply_one(vault, action, rel, target_name, first_seen=None):
    src = os.path.join(vault, rel)
    if not os.path.isfile(src):
        return "missing: %s" % rel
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
        m = re.match(r"^- \[[xX]\] \*\*(append|archive)\*\* \[\[([^\]]+)\]\](?: → \[\[Resources/People/([^\]]+)\]\])?.*<!--stray\|(?:append|archive)\|(.*?)-->", line)
        if m:
            action, _name, target, rel = m.groups()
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
    ap.add_argument("--data", help="directory for state.json (first-seen dates); required for --job")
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
        props, other = scan(a.vault, a.min_age_hours, first_seen=fs)
        old = open(rp, encoding="utf-8").read() if os.path.exists(rp) else ""
        new = merge_review(old, render_review(props, other))
        changed = new != old
        if changed and not a.dry_run:
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            open(rp, "w", encoding="utf-8").write(new)
        live = {p["rel"] for p in props} | {p["rel"] for p in other}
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
        props, other = scan(a.vault, a.min_age_hours, first_seen=fs)
        text = render_review(props, other)
        if a.dry_run:
            print(text)
        else:
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            open(rp, "w", encoding="utf-8").write(text)
            print("wrote %s: %d proposal(s), %d other loose note(s)" % (REVIEW_REL, len(props), len(other)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
