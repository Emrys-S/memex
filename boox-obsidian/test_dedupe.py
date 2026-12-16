"""Page-level dedupe (2026-12-12): a page is imported once, whatever its notebook is called on the
tablet and wherever its note now sits in the vault. Notebook titles here are made up."""
import json, os, shutil, tempfile, time, unittest
from pathlib import Path
import fitz
import boox_to_obsidian as b

PATCHED = ("BOOX_FOLDER", "VAULT_INBOX", "VAULT_PEOPLE", "VAULT_ROOT", "VAULT_TOPICS", "PROCESSED_LOG",
           "PAGE_INDEX", "PAGE_CACHE", "TASKS_SYNC_STATE", "MARVIN_API_KEY", "requests",
           "ocr_with_claude", "classify_note", "read_heading", "notify_telegram", "_INDEX")


class Resp:
    status_code, text = 200, ""
    def __init__(self, js): self._js = js
    def json(self): return self._js


class FakeMarvin:
    def __init__(self): self.created = 0
    def post(self, url, json=None, headers=None, timeout=None):
        self.created += 1
        return Resp({"_id": f"id{self.created}"})


class Dedupe(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.drive, self.vault, self.data = self.d / "gdrive", self.d / "vault", self.d / "data"
        self.inbox = self.vault / "Inbox/Boox notes"
        for p in (self.drive, self.inbox, self.vault / "Resources/People", self.vault / "Daily",
                  self.vault / "Projects/Tasks", self.data):
            p.mkdir(parents=True)
        (self.vault / "Projects/Tasks/Tasks.md").write_text("")
        self.saved = {k: getattr(b, k) for k in PATCHED}
        b.BOOX_FOLDER, b.VAULT_INBOX = str(self.drive), str(self.inbox)
        b.VAULT_PEOPLE, b.VAULT_ROOT = str(self.vault / "Resources/People"), str(self.vault)
        b.VAULT_TOPICS = str(self.vault / "Resources/Topics")
        b.PROCESSED_LOG, b.PAGE_INDEX = self.data / "processed.json", self.data / "page_index.json"
        b.PAGE_CACHE, b.TASKS_SYNC_STATE = self.data / "pages", self.data / "tasks_sync.json"
        b.MARVIN_API_KEY = "k"
        self.marvin = FakeMarvin(); b.requests = self.marvin
        self.ocr_pages = 0
        def fake_ocr(images):
            self.ocr_pages += len(images)
            return [(f"Handwriting from {img.name}\nT: Water the ferns", img) for _, img in images]
        b.ocr_with_claude = fake_ocr
        b.classify_note = lambda title, text: "other"
        b.read_heading = lambda text: None
        b.notify_telegram = lambda text: None
        b._INDEX = None
        self.processed = b.load_processed()
        self.clock = time.time() - 10000

    def tearDown(self):
        for k, v in self.saved.items(): setattr(b, k, v)
        shutil.rmtree(self.d)

    # helpers
    def export(self, rel, pages, stamp="1"):
        """Write a notebook PDF the way the tablet does: same pages, fresh metadata each export."""
        path = self.drive / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = fitz.open()
        for text in pages:
            pg = doc.new_page(width=300, height=400)
            pg.insert_text((30, 80), text, fontsize=20)
        doc.set_metadata({"creationDate": f"D:2026121{stamp}000000", "title": f"export {stamp}"})
        doc.save(str(path)); doc.close()
        self.clock += 100
        os.utime(path, (self.clock, self.clock))     # a new export always has a new mtime
        return str(path)

    def run_pdf(self, path):
        b.process_pdf(path, self.processed)

    def notes(self):
        return sorted(str(p.relative_to(self.inbox)) for p in self.inbox.rglob("*.md"))

    # tests
    def test_rename_is_not_reimported(self):
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"]))
        self.assertEqual(self.ocr_pages, 2)
        self.assertEqual(self.notes(), ["Work-Garden Plans.md"])
        self.run_pdf(self.export("Work/Seed Order.pdf", ["fern bed", "tomato row"], stamp="2"))
        self.assertEqual(self.ocr_pages, 2)                       # nothing OCR'd again
        self.assertEqual(self.notes(), ["Work-Garden Plans.md"])  # no second note
        self.assertEqual(self.processed[str(self.drive / "Work/Seed Order.pdf")]["pages"], 2)
        self.assertEqual(self.marvin.created, 1)                  # task not created twice

    def test_naming_scheme_change_is_not_reimported(self):
        self.run_pdf(self.export("Garden Plans.pdf", ["fern bed"]))
        self.run_pdf(self.export("Personal/Garden Plans.pdf", ["fern bed"], stamp="2"))  # stem now Personal-...
        self.assertEqual(self.ocr_pages, 1)
        self.assertEqual(self.notes(), ["Garden Plans.md"])

    def test_note_moved_out_of_inbox_is_not_recreated(self):
        pdf = self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"])
        self.run_pdf(pdf)
        filed = self.vault / "Archive"; filed.mkdir()
        shutil.move(str(self.inbox / "Work-Garden Plans.md"), filed / "Garden Plans.md")
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"], stamp="2"))
        self.assertEqual(self.ocr_pages, 2)
        self.assertEqual(self.notes(), [])                        # not recreated
        # a page added later goes to a new note holding only that page, with a warning
        with self.assertLogs(b.log, "WARNING") as logs:
            self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row", "bean poles"], stamp="3"))
        self.assertEqual(self.ocr_pages, 3)
        self.assertTrue(any("not found" in m for m in logs.output))
        self.assertEqual(self.notes(), ["Work-Garden Plans.md"])
        text = (self.inbox / "Work-Garden Plans.md").read_text()
        self.assertIn("## Page 3", text); self.assertNotIn("p1.jpg", text)
        self.assertIn("Garden Plans", (filed / "Garden Plans.md").read_text())  # filed note untouched

    def test_new_page_in_known_notebook_is_appended(self):
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"]))
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row", "bean poles"], stamp="2"))
        self.assertEqual(self.ocr_pages, 3)
        self.assertEqual(self.notes(), ["Work-Garden Plans.md"])
        text = (self.inbox / "Work-Garden Plans.md").read_text()
        self.assertEqual(text.count("Handwriting from Work-Garden Plans-p3.jpg"), 1)
        self.assertEqual(text.count("Handwriting from Work-Garden Plans-p1.jpg"), 1)

    def test_new_page_after_rename_goes_to_the_original_note(self):
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"]))
        self.run_pdf(self.export("Work/Allotment.pdf", ["fern bed", "tomato row", "bean poles"], stamp="2"))
        self.assertEqual(self.ocr_pages, 3)
        self.assertEqual(self.notes(), ["Work-Garden Plans.md"])
        self.assertIn("### Page 3", (self.inbox / "Work-Garden Plans.md").read_text())

    def test_note_moved_within_inbox_still_gets_new_pages(self):
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed"]))
        (self.inbox / "Sorted").mkdir()
        shutil.move(str(self.inbox / "Work-Garden Plans.md"), self.inbox / "Sorted/Work-Garden Plans.md")
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"], stamp="2"))
        self.assertEqual(self.notes(), ["Sorted/Work-Garden Plans.md"])
        self.assertIn("### Page 2", (self.inbox / "Sorted/Work-Garden Plans.md").read_text())

    def test_restart_with_existing_state(self):
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"]))
        # restart: state read back from /data, then the tablet re-exports the notebook
        b._INDEX = None; self.processed = b.load_processed()
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"], stamp="2"))
        self.assertEqual(self.ocr_pages, 2)
        # even with processed.json gone, the page index alone prevents a re-import
        b.PROCESSED_LOG.unlink(); b._INDEX = None; self.processed = b.load_processed()
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"], stamp="3"))
        self.assertEqual(self.ocr_pages, 2)
        self.assertEqual(self.notes(), ["Work-Garden Plans.md"])

    def test_restart_with_only_processed_json_seeds_the_index(self):
        pdf = self.export("Work/Garden Plans.pdf", ["fern bed", "tomato row"])
        self.run_pdf(pdf)
        b.PAGE_INDEX.unlink(); b._INDEX = None; self.processed = b.load_processed()
        counts = b.seed_index(self.processed)
        self.assertEqual(counts["seeded_pages"], 2)
        self.run_pdf(self.export("Work/Garden Plans copy.pdf", ["fern bed", "tomato row"], stamp="2"))
        self.assertEqual(self.ocr_pages, 2)

    def test_dry_run_lists_only_new_pages_and_writes_nothing(self):
        self.run_pdf(self.export("Work/Garden Plans.pdf", ["fern bed"]))
        self.export("Work/Seed Order.pdf", ["fern bed"], stamp="2")             # a rename
        self.export("Work/Pond.pdf", ["lilies", "pump"], stamp="3")             # really new
        before = sorted(p.name for p in self.d.rglob("*"))
        todo = b.dry_run(self.processed)
        self.assertEqual(todo, [(str(self.drive / "Work/Pond.pdf"), [1, 2])])
        self.assertEqual(self.ocr_pages, 1)
        self.assertEqual(sorted(p.name for p in self.d.rglob("*")), before)

    def test_reused_default_name_with_new_pages_is_read_in_full(self):
        self.run_pdf(self.export("Work/Notepad1.pdf", ["fern bed", "tomato row"]))
        self.run_pdf(self.export("Work/Notepad1.pdf", ["pond lilies", "pump size", "fish"], stamp="2"))
        self.assertEqual(self.ocr_pages, 5)                       # all three new pages read
        self.assertEqual(len(self.notes()), 2)                    # old note kept, new one beside it

    def test_handwriting_added_to_page_one_is_not_a_new_notebook(self):
        self.run_pdf(self.export("Work/Notepad1.pdf", ["fern bed", "tomato row"]))
        self.run_pdf(self.export("Work/Notepad1.pdf", ["fern bed + mulch", "tomato row"], stamp="2"))
        self.assertEqual(self.ocr_pages, 2)
        self.assertEqual(len(self.notes()), 1)


if __name__ == "__main__": unittest.main()
