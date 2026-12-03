FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir requests anthropic pymupdf

COPY capture_watcher.py capture_core.py capture_dispatch.py newsletter_registry.py zotero_core.py ./

CMD ["python3", "-u", "capture_watcher.py"]
