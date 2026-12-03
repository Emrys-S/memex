FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir "mcp[cli]"

COPY zotero_core.py mcp_server.py cli.py ./

CMD ["python3", "-u", "mcp_server.py"]
