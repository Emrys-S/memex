#!/usr/bin/env python3
"""Compare two models' transcriptions page by page and write report.html (local only: it shows your handwriting).

  python3 compare.py claude-sonnet-5-5 gemma4_12b

For each page it shows the image beside only the places where the two disagree, so judging takes seconds, not a full re-read.
You tick which side is right per difference (in the browser); the tally and the symbol table are the result. Also reports
how many words each model changed that the OTHER one left alone in the '[sic]' sense of unrequested correction is left
to your eye: look at the highlighted differences for a model that 'fixed' something the page does not say.
"""
import base64
import difflib
import html
import re
import sys

from common import PAGES, SYMBOLS, load_pages, result_path

TOKEN = re.compile(r"\S+")


def words(t: str) -> list:
    return TOKEN.findall(t)


def diffs(a: list, b: list, ctx: int = 4) -> list:
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        out.append({"before": " ".join(a[max(0, i1 - ctx):i1]), "a": " ".join(a[i1:i2]), "b": " ".join(b[j1:j2]),
                    "after": " ".join(a[i2:i2 + ctx])})
    return out


def sym_counts(t: str) -> dict:
    return {k: len(rx.findall(t)) for k, rx in SYMBOLS.items()}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    ma, mb = sys.argv[1], sys.argv[2]
    pages, rows, totals = load_pages(), [], {"pages": 0, "diffs": 0, "wordsA": 0, "wordsB": 0}
    sym_tot = {k: [0, 0] for k in SYMBOLS}
    sym_mismatch = []
    for p in pages:
        fa, fb = result_path(ma, p["id"]), result_path(mb, p["id"])
        if not (fa.exists() and fb.exists()):
            continue
        ta, tb = fa.read_text(encoding="utf-8"), fb.read_text(encoding="utf-8")
        wa, wb = words(ta), words(tb)
        d = diffs(wa, wb)
        sa, sb = sym_counts(ta), sym_counts(tb)
        for k in SYMBOLS:
            sym_tot[k][0] += sa[k]; sym_tot[k][1] += sb[k]
            if sa[k] != sb[k]:
                sym_mismatch.append(f"{p['id']} {k}: {ma}={sa[k]} {mb}={sb[k]}")
        totals["pages"] += 1; totals["diffs"] += len(d); totals["wordsA"] += len(wa); totals["wordsB"] += len(wb)
        img = base64.b64encode((PAGES / f"{p['id']}.jpg").read_bytes()).decode()
        rows.append((p, img, d, len(wa), len(wb)))
    h = ["<meta charset=utf-8><title>OCR bake-off</title><style>body{font:15px system-ui;max-width:1100px;margin:2em auto;padding:0 1em}"
         "section{border-top:2px solid #888;margin-top:2em;padding-top:1em;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:1.5em}"
         "img{max-width:100%;border:1px solid #ccc}.d{margin:.4em 0;padding:.4em .6em;border-left:3px solid #c80}.a{background:#fde;padding:0 3px}"
         ".b{background:#def;padding:0 3px}.c{color:#777}label{margin-right:1em}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.2em .6em}</style>",
         f"<h1>OCR bake-off</h1><p><span class=a>A = {html.escape(ma)}</span> &nbsp; <span class=b>B = {html.escape(mb)}</span> &nbsp; "
         f"{totals['pages']} pages, {totals['diffs']} differences, words A {totals['wordsA']} / B {totals['wordsB']}.</p>",
         "<h2>Routing symbols (counts across all pages)</h2><table><tr><th>symbol</th><th>A</th><th>B</th></tr>" +
         "".join(f"<tr><td>{html.escape(k)}</td><td>{v[0]}</td><td>{v[1]}</td></tr>" for k, v in sym_tot.items()) + "</table>"]
    if sym_mismatch:
        h.append("<p>Pages where the symbol counts differ: " + html.escape("; ".join(sym_mismatch)) + "</p>")
    h.append("<h2>Differences: tick who is right</h2><p class=c>Only places where A and B disagree are listed.</p>")
    for p, img, d, na, nb in rows:
        items = "".join(
            f"<div class=d><span class=c>…{html.escape(x['before'])}</span> <span class=a>{html.escape(x['a']) or '∅'}</span> "
            f"<span class=b>{html.escape(x['b']) or '∅'}</span> <span class=c>{html.escape(x['after'])}…</span><br>"
            f"<label><input type=radio name=\"{p['id']}-{i}\">A right</label><label><input type=radio name=\"{p['id']}-{i}\">B right</label>"
            f"<label><input type=radio name=\"{p['id']}-{i}\">both wrong</label></div>" for i, x in enumerate(d))
        h.append(f"<section><div><h3>{p['id']} <span class=c>{html.escape(p['note'])}</span></h3><img src='data:image/jpeg;base64,{img}'></div>"
                 f"<div><p class=c>{len(d)} differences ({na} vs {nb} words)</p>{items or '<p>identical</p>'}</div></section>")
    (PAGES.parent / "report.html").write_text("\n".join(h), encoding="utf-8")
    print(f"wrote report.html: {totals['pages']} pages, {totals['diffs']} differences")
    print("symbols (A vs B):", {k: tuple(v) for k, v in sym_tot.items()})


if __name__ == "__main__":
    main()
