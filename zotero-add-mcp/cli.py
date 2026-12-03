"""Operator CLI, run inside the container: docker exec zotero-add-mcp python3 cli.py <command>.

  collections                      list collection names
  mkcollection NAME [PARENT]       create a collection, under PARENT if given (not exposed to the agents)
  add JSON                         one item, as a JSON object of add_to_zotero arguments
  collect TITLE COLLECTION         also file an existing item (exact title) in a collection
  list COLLECTION                  titles in a collection
  batch FILE.json                  a JSON list of such objects, continuing past failures
"""
import json, sys

from zotero_core import Zotero, ZoteroError

z = Zotero()
cmd, args = sys.argv[1], sys.argv[2:]
try:
    if cmd == "collections":
        print("\n".join(sorted(z.collections())))
    elif cmd == "mkcollection":
        print(z.create_collection(args[0], args[1] if len(args) > 1 else ""))
    elif cmd == "add":
        print(z.add(**json.loads(args[0])))
    elif cmd == "collect":
        print(z.add_to_collection(args[0], args[1]))
    elif cmd == "list":
        print("\n".join(z.collection_items(args[0])))
    elif cmd == "batch":
        for item in json.load(open(args[0])):
            try:
                print("OK  ", z.add(**item))
            except ZoteroError as e:
                print("FAIL", item.get("title", "?")[:70], "->", e)
except ZoteroError as e:
    sys.exit(f"Error: {e}")
