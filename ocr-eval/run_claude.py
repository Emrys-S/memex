#!/usr/bin/env python3
"""Transcribe the same pages with the pipeline's current model (OCR_MODEL, claude-sonnet-5-5) so it is the baseline arm.

Runs inside the existing boox-watcher container on the NAS, which already holds the Anthropic key: the key never reaches this
Mac, and the pages go to the same API they already go to. Pages are copied to a temp folder in the container and deleted after.

  python3 run_claude.py
"""
import json
import subprocess
import sys

from common import PAGES, PROMPT, load_pages, result_path

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=25", "schoerro-lan"]  # alias in ~/.ssh/config
DOCKER = "sudo /usr/local/bin/docker"
REMOTE = r'''
import anthropic, base64, json, os, sys, time
c = anthropic.Anthropic(); model = os.environ.get("OCR_MODEL", "claude-sonnet-5-5")
prompt = open("/tmp/ocr-eval/prompt.txt").read(); out = {}
for pid in json.load(open("/tmp/ocr-eval/ids.json")):
    img = base64.standard_b64encode(open(f"/tmp/ocr-eval/{pid}.jpg", "rb").read()).decode(); t = time.time()
    m = c.messages.create(model=model, max_tokens=2048, messages=[{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}}, {"type": "text", "text": prompt}]}])
    out[pid] = "".join(b.text for b in m.content if getattr(b, "type", "") == "text").strip()
    print(pid, round(time.time() - t), "s", file=sys.stderr)
print(json.dumps({"model": model, "pages": out}))
'''


def sh(cmd, **kw):
    return subprocess.run(SSH + [cmd], capture_output=True, text=True, **kw)


def main():
    pages = load_pages()
    if not pages:
        sys.exit("no pages: run pick_pages.py first")
    ids = [p["id"] for p in pages]
    sh(f"{DOCKER} exec boox-watcher mkdir -p /tmp/ocr-eval")
    for name, data in [("prompt.txt", PROMPT.encode()), ("ids.json", json.dumps(ids).encode()), ("run.py", REMOTE.encode())] + \
                      [(f"{i}.jpg", (PAGES / f"{i}.jpg").read_bytes()) for i in ids]:
        r = subprocess.run(SSH + [f"{DOCKER} exec -i boox-watcher sh -c 'cat > /tmp/ocr-eval/{name}'"], input=data, capture_output=True)
        if r.returncode:
            sys.exit(f"upload of {name} failed: {r.stderr.decode()[:200]}")
    r = sh(f"{DOCKER} exec boox-watcher python3 /tmp/ocr-eval/run.py")
    sh(f"{DOCKER} exec boox-watcher rm -rf /tmp/ocr-eval")
    if r.returncode:
        sys.exit(f"remote run failed: {r.stderr[-400:]}")
    data = json.loads(r.stdout.strip().splitlines()[-1])
    for pid, text in data["pages"].items():
        p = result_path(data["model"], pid); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text + "\n", encoding="utf-8")
    print(f"{data['model']}: {len(data['pages'])} pages written")


if __name__ == "__main__":
    main()
