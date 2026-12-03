#!/usr/bin/env python3
"""memex_lint.py -- check the vault's managed notes against memex-lint/schema.json.

Stdlib only and Python 3.8-compatible, so it runs on the Mac, on the NAS host (python3 3.8) and in a container.

    python3 memex_lint.py --vault "/Users/emrys/Obsidian Vault"            # summary + first examples per rule
    python3 memex_lint.py --vault ... --all                                  # every finding
    python3 memex_lint.py --vault ... --json                                 # machine-readable
    python3 memex_lint.py --vault ... --report "Review/Vault lint.md"        # also write a markdown report note into the vault
    python3 memex_lint.py --vault ... --type link-post --rule E003           # filter

Exit code 1 when there is at least one error (E...), 0 otherwise. Read-only except for --report.
Free-form folders (Projects, Personal, Apple notes, ...) are not checked; see the schema's `doc`.
"""
import argparse
import collections
import datetime
import json
import os
import re
import sys
import unicodedata
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
EXCLUDED = ("personal/networking", "google drive", "archive")

RULES = {
    "E001": "managed folder: note has no frontmatter",
    "E002": "type does not match the folder's expected type",
    "E003": "required field missing or empty",
    "E004": "value not allowed for this field",
    "E005": "date is not a valid YYYY-MM-DD",
    "E006": "duplicate '## ' heading in one file",
    "E007": "week field does not match the file name",
    "E008": "frontmatter is not closed",
    "W001": "missing 'type' (legacy: pipeline predates the schema)",
    "W002": "link is a bare domain or homepage, not an article URL",
    "W003": "link note has neither '## Archived content' nor '## Summary'",
    "W004": "title does not match the file name",
    "W005": "same link captured in more than one note",
    "W006": "author wikilink points to a People note that does not exist",
    "W007": "unknown note type",
    "W008": "list field is empty",
}


def nfc(s):
    return unicodedata.normalize("NFC", s)


def parse_frontmatter(text):
    """Return (dict, body) / (None, text) when there is no frontmatter / ('BROKEN', text) when unclosed."""
    if not text.startswith("---"):
        return None, text
    m = re.match(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", text, re.S)
    if not m:
        return "BROKEN", text
    d, cur = {}, None
    for line in m.group(1).split("\n"):
        k = re.match(r"^([A-Za-z_][\w-]*):[ \t]*(.*)$", line)
        if k:
            cur = k.group(1)
            v = k.group(2).strip()
            if v.startswith("[") and v.endswith("]"):
                v = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
            elif len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            d[cur] = v
        elif re.match(r"^\s+- ", line) and cur:
            item = line.strip()[2:].strip().strip("\"'")
            if not isinstance(d.get(cur), list):
                d[cur] = [] if d.get(cur, "") == "" else [d[cur]]
            d[cur].append(item)
    return d, text[m.end():]


def is_empty(v):
    return v is None or v == "" or v == []


class Finding(object):
    def __init__(self, rule, path, msg="", ftype=""):
        self.rule, self.path, self.msg, self.ftype = rule, path, msg, ftype

    def as_dict(self):
        return {"rule": self.rule, "path": self.path, "message": self.msg, "type": self.ftype}


def folder_map(schema):
    """[(folder, type_name, spec)] longest folder first."""
    out = []
    for tname, spec in schema["types"].items():
        for f in spec.get("folders", []):
            out.append((f, tname, spec))
    out.sort(key=lambda x: -len(x[0]))
    return out


def classify(rel, fmap):
    parent = os.path.dirname(rel)
    for folder, tname, spec in fmap:
        if parent == folder or (spec.get("recursive") and parent.startswith(folder + "/")):
            return tname, spec
    return None, None


def valid_date(s):
    try:
        datetime.datetime.strptime(str(s), "%Y-%m-%d")
        return True
    except ValueError:
        return False


def iso_week_of(name):
    return os.path.splitext(name)[0]


def norm_title(s):
    return re.sub(r"[^a-z0-9]", "", nfc(str(s)).lower())


def lint(vault, schema, only_type=None):
    findings = []
    fmap = folder_map(schema)
    known_types = set(schema["types"]) | set(schema.get("meta_types", {}).get("values", []))
    people = set()
    pdir = os.path.join(vault, "Resources", "People")
    if os.path.isdir(pdir):
        people = {nfc(f[:-3]) for f in os.listdir(pdir) if f.endswith(".md")}
    link_owner = collections.defaultdict(list)
    n_files = 0
    for dp, dn, fn in os.walk(vault):
        dn[:] = sorted(d for d in dn if not d.startswith("."))
        rel_dir = os.path.relpath(dp, vault)
        low = rel_dir.lower()
        if any(low == e or low.startswith(e + "/") for e in EXCLUDED):
            continue
        for f in sorted(fn):
            if not f.endswith(".md"):
                continue
            n_files += 1
            rel = nfc(os.path.normpath(os.path.join(rel_dir, f)))
            try:
                text = open(os.path.join(dp, f), encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            fm, body = parse_frontmatter(text)
            tname, spec = classify(rel, fmap)
            if tname is None:
                if isinstance(fm, dict) and fm.get("type") and fm["type"] not in known_types:
                    findings.append(Finding("W007", rel, "type: %s" % fm["type"]))
                continue
            if only_type and tname != only_type:
                continue
            add = lambda rule, msg="": findings.append(Finding(rule, rel, msg, tname))
            if fm == "BROKEN":
                add("E008")
                continue
            if fm is None:
                add("E001")
                continue
            t = fm.get("type")
            if is_empty(t):
                if spec.get("legacy_missing_type"):
                    add("W001", "expected type: %s" % tname)
                else:
                    add("E003", "type")
            elif t != tname:
                add("E002", "type is %r, folder expects %r" % (t, tname))
            for k in spec.get("required", []):
                if k == "type":
                    continue
                if k not in fm or is_empty(fm[k]):
                    if k in spec.get("list_fields", []) and k in fm:
                        add("W008", k)
                    else:
                        add("E003", k)
            for k, allowed in spec.get("enums", {}).items():
                vals = fm.get(k)
                if is_empty(vals):
                    continue
                for v in (vals if isinstance(vals, list) else [vals]):
                    if v not in allowed:
                        add("E004", "%s=%s (allowed: %s)" % (k, v, ", ".join(allowed)))
            if "status" in fm and not is_empty(fm["status"]) and fm["status"] not in schema["common"]["status_values"]:
                add("E004", "status=%s (allowed: %s)" % (fm["status"], ", ".join(schema["common"]["status_values"])))
            for k in spec.get("date_fields", []):
                if k in fm and not is_empty(fm[k]) and not valid_date(fm[k]):
                    add("E005", "%s=%s" % (k, fm[k]))
            checks = spec.get("checks", [])
            if "title_matches_filename" in checks and fm.get("title"):
                if norm_title(fm["title"]) != norm_title(os.path.splitext(f)[0]):
                    add("W004", "title=%r" % fm["title"])
            if "link_not_bare_domain" in checks:
                link = fm.get("link", "")
                if isinstance(link, str) and link:
                    u = urlparse(link)
                    if not u.netloc or u.path in ("", "/"):
                        add("W002", link)
                    key = link.split("#")[0].rstrip("/")
                    link_owner[key].append(rel)
            if "has_archived_or_summary" in checks:
                if "## Archived content" not in body and "## Summary" not in body:
                    add("W003")
            if "week_matches_filename" in checks and fm.get("week") and fm["week"] != iso_week_of(f):
                add("E007", "week=%s file=%s" % (fm["week"], f))
            if "unique_headings" in checks:
                heads = re.findall(r"(?m)^## (.+?)\s*$", body)
                dup = sorted({h for h in heads if heads.count(h) > 1})
                if dup:
                    add("E006", "; ".join(dup[:3]))
            au = fm.get("author", "")
            if isinstance(au, str):
                m = re.match(r"^\[\[Resources/People/(.+?)(?:\|.*)?\]\]$", au)
                if m and fm.get("source") in spec.get("author_note_sources", [fm.get("source")]) and nfc(m.group(1)) not in people:
                    add("W006", m.group(1))
    for link, owners in link_owner.items():
        if len(owners) > 1:
            for o in owners:
                findings.append(Finding("W005", o, "%s also in %d other note(s)" % (link[:70], len(owners) - 1), "link-post"))
    return findings, n_files


def render_text(findings, n_files, examples, show_all):
    by_rule = collections.defaultdict(list)
    for f in findings:
        by_rule[f.rule].append(f)
    errs = sum(len(v) for r, v in by_rule.items() if r.startswith("E"))
    warns = sum(len(v) for r, v in by_rule.items() if r.startswith("W"))
    lines = ["memex-lint: %d notes scanned, %d error(s), %d warning(s)" % (n_files, errs, warns)]
    for rule in sorted(by_rule):
        lst = by_rule[rule]
        lines.append("")
        lines.append("%s  %-4d %s" % (rule, len(lst), RULES[rule]))
        for f in (lst if show_all else lst[:examples]):
            lines.append("    %s%s" % (f.path, ("  [" + f.msg + "]") if f.msg else ""))
        if not show_all and len(lst) > examples:
            lines.append("    ... %d more" % (len(lst) - examples))
    return "\n".join(lines), errs


def render_report(findings, n_files, schema_version):
    by_rule = collections.defaultdict(list)
    for f in findings:
        by_rule[f.rule].append(f)
    errs = sum(len(v) for r, v in by_rule.items() if r.startswith("E"))
    warns = sum(len(v) for r, v in by_rule.items() if r.startswith("W"))
    out = ["---", "type: lint-report", "date: %s" % datetime.date.today().isoformat(), "---", "",
           "# Vault lint -- %s" % datetime.date.today().isoformat(), "",
           "%d notes scanned against schema v%s: **%d error(s)**, %d warning(s). Rules and types: `memex-lint/schema.json` in the nas-ops repo." % (n_files, schema_version, errs, warns), ""]
    for rule in sorted(by_rule):
        lst = by_rule[rule]
        out.append("## %s (%d): %s" % (rule, len(lst), RULES[rule]))
        out.append("")
        for f in lst[:25]:
            out.append("- [[%s]]%s" % (f.path[:-3] if f.path.endswith(".md") else f.path, (" -- " + f.msg) if f.msg else ""))
        if len(lst) > 25:
            out.append("- ... %d more (run `memex_lint.py --all`)" % (len(lst) - 25))
        out.append("")
    if not by_rule:
        out.append("No findings.")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vault", required=True)
    ap.add_argument("--schema", default=os.path.join(HERE, "schema.json"))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true", help="list every finding, not just examples")
    ap.add_argument("--examples", type=int, default=5)
    ap.add_argument("--type", help="only lint this note type")
    ap.add_argument("--rule", help="only show this rule code")
    ap.add_argument("--report", help="write a markdown report note to this vault-relative path")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.vault):
        print("vault not found: %s" % a.vault, file=sys.stderr)
        return 2
    schema = json.load(open(a.schema, encoding="utf-8"))
    findings, n = lint(a.vault, schema, a.type)
    if a.rule:
        findings = [f for f in findings if f.rule == a.rule]
    if a.report:
        path = os.path.join(a.vault, a.report)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(render_report(findings, n, schema.get("version")))
    if a.json:
        print(json.dumps({"scanned": n, "findings": [f.as_dict() for f in findings]}, indent=1))
        return 1 if any(f.rule.startswith("E") for f in findings) else 0
    text, errs = render_text(findings, n, a.examples, a.all)
    print(text)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
