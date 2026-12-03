#!/usr/bin/env python3
"""Transcribe the picked pages with a local Ollama vision model, using the pipeline's own prompt.

  ollama serve &                       # the server must be running
  ollama pull gemma4:12b               # plain tags only: the *-mlx tags are for Apple Silicon, this Mac is Intel;
                                       # and never the *-cloud tags (they send pages to Ollama's servers)
  python3 run_ollama.py gemma4:12b [--only page03]

Resumable: pages that already have a result are skipped. Temperature 0 so a re-run gives the same text.
Stdlib only. Each page is slow on an Intel CPU; the elapsed time is printed so the cost is visible.
"""
import argparse
import base64
import json
import sys
import time
import urllib.request

from common import PROMPT, PAGES, load_pages, result_path

URL = "http://localhost:11434/api/chat"


def ask(model: str, image: bytes) -> str:
    body = {"model": model, "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 2048},
            "messages": [{"role": "user", "content": PROMPT, "images": [base64.b64encode(image).decode()]}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3600) as r:
        return json.loads(r.read())["message"]["content"].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    if a.model.endswith("-cloud") or a.model == "gemma4:cloud":
        sys.exit("refusing a cloud tag: it would send your handwritten pages off the machine")
    pages = [p for p in load_pages() if not a.only or p["id"] == a.only]
    if not pages:
        sys.exit("no pages: run pick_pages.py first")
    for p in pages:
        out = result_path(a.model, p["id"])
        if out.exists():
            print(f"{p['id']}: already done"); continue
        t = time.time()
        try:
            text = ask(a.model, (PAGES / f"{p['id']}.jpg").read_bytes())
        except Exception as e:
            print(f"{p['id']}: FAILED ({e})"); continue
        if not text.strip():
            print(f"{p['id']}: EMPTY reply (model produced no transcription); not saved"); continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"{p['id']}: {len(text.split())} words in {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
