import os, shutil, tempfile, unittest
from pathlib import Path
import fitz
import boox_to_obsidian as b


class T(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.saved = {k: getattr(b, k) for k in ("BOOX_FOLDER", "VAULT_INBOX", "VAULT_PEOPLE", "VAULT_TOPICS", "VAULT_ROOT",
                      "PAGE_CACHE", "PROCESSED_LOG", "PAGE_INDEX", "_INDEX", "ocr_with_claude", "read_heading", "classify_note", "notify_telegram")}
        v = self.d / "vault"
        b.BOOX_FOLDER = str(self.d / "gdrive"); b.VAULT_ROOT = str(v)
        b.VAULT_INBOX = str(v / "Inbox/Boox notes"); b.VAULT_PEOPLE = str(v / "Resources/People")
        b.VAULT_TOPICS = str(v / "Resources/Topics"); b.PAGE_CACHE = self.d / "cache"; b.PROCESSED_LOG = self.d / "p.json"
        b.PAGE_INDEX = self.d / "page_index.json"; b._INDEX = None   # page-level dedupe state
        b.notify_telegram = lambda t: None
        b.classify_note = lambda *a: "person"
        self.read = []
        def ocr(images):
            out = []
            for _, img in images:
                n = int(img.stem.rsplit("-p", 1)[1])
                self.read.append(n)
                out.append((self.pages[n - 1], img))
            return out
        b.ocr_with_claude = ocr
        self.heads = {}
        b.read_heading = lambda text: (dict(self.heads[text], raw=text) if text in self.heads else None)
        (self.d / "gdrive/Work").mkdir(parents=True)
        self.state = {}
        self.clock = 1000

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(b, k, v)
        shutil.rmtree(self.d)

    def run_pdf(self, name, pages):
        self.pages, self.read = pages, []
        path = self.d / "gdrive/Work" / name
        doc = fitz.open()
        for text in pages:
            doc.new_page().insert_text((72, 72), text)
        doc.save(str(path)); doc.close()
        self.clock += 100
        os.utime(path, (self.clock, self.clock))
        b.process_pdf(str(path), self.state)
        return self.state[str(path)]

    def v(self, rel):
        return self.d / "vault" / rel

    def test_person_and_topic(self):
        self.heads["Beekeeping : Ana Example (Hive Co)"] = {"person": "Ana Example", "org": "Hive Co", "topic": "Beekeeping"}
        e = self.run_pdf("Notepad2.pdf", ["Beekeeping : Ana Example (Hive Co)", "page two"])
        note = self.v("Inbox/Boox notes/Meetings & events/Beekeeping - Ana Example (Hive Co).md")
        self.assertIn("page two", note.read_text())
        link = "![[Inbox/Boox notes/Meetings & events/Beekeeping - Ana Example (Hive Co)]]"
        self.assertIn(link, self.v("Resources/Topics/Beekeeping.md").read_text())
        person = self.v("Resources/People/Ana Example.md").read_text()
        self.assertIn(link, person); self.assertIn("Hive Co", person)
        self.assertTrue(self.v("Inbox/Boox notes/assets/Beekeeping - Ana Example (Hive Co)/Work-Notepad2-p1.jpg").is_file())
        self.assertFalse(self.v("Inbox/Boox notes/assets/Work-Notepad2").exists())
        self.assertEqual(e["note"], str(note))
        # more pages go to the same note
        e = self.run_pdf("Notepad2.pdf", ["Beekeeping : Ana Example (Hive Co)", "page two", "page three"])
        self.assertEqual(self.read, [3]); self.assertIn("page three", note.read_text()); self.assertEqual(e["note"], str(note))

    def test_person_only_then_append(self):
        self.heads["Rowan Example (Orchard Trust)"] = {"person": "Rowan Example", "org": "Orchard Trust", "topic": ""}
        self.run_pdf("Notepad3.pdf", ["Rowan Example (Orchard Trust)"])
        person = self.v("Resources/People/Rowan Example.md")
        self.assertIn("Orchard Trust", person.read_text()); self.assertIn("Rowan Example (Orchard Trust)", person.read_text())
        self.run_pdf("Notepad3.pdf", ["Rowan Example (Orchard Trust)", "follow up"])
        self.assertEqual(self.read, [2]); self.assertIn("follow up", person.read_text())
        self.assertEqual(list(self.v("Resources/People").iterdir()), [person])

    def test_reused_notebook_is_read_from_page_one_and_keeps_old_images(self):
        self.heads["First subject"] = {"person": "", "org": "", "topic": "First"}
        self.heads["Another thing entirely"] = {"person": "", "org": "", "topic": "Another"}
        self.run_pdf("Notepad4.pdf", ["First subject"])
        img = self.v("Inbox/Boox notes/assets/First/Work-Notepad4-p1.jpg"); before = img.read_bytes()
        self.run_pdf("Notepad4.pdf", ["Another thing entirely"])      # same page count, new content
        self.assertTrue(self.v("Inbox/Boox notes/Meetings & events/Another.md").is_file())
        self.assertEqual(img.read_bytes(), before)

    def test_moved_note_plus_new_title_page(self):
        # what happened on 2026-12-12: the old one-page note was gone and the name was reused
        self.run_pdf("Notepad5.pdf", ["just a test"])
        self.v("Inbox/Boox notes/Work-Notepad5.md").unlink()
        self.heads["Beekeeping heading"] = {"person": "", "org": "", "topic": "Beekeeping"}
        self.run_pdf("Notepad5.pdf", ["Beekeeping heading", "second"])
        self.assertIn("Beekeeping heading", self.v("Inbox/Boox notes/Meetings & events/Beekeeping.md").read_text())

    def test_no_heading_is_never_filed_as_a_person_called_notepad(self):
        self.run_pdf("Notepad6.pdf", ["- milk\n- eggs"])
        self.assertTrue(self.v("Inbox/Boox notes/Work-Notepad6.md").is_file())
        self.assertFalse(self.v("Resources/People").exists() and any(self.v("Resources/People").iterdir()))

    def test_named_notebook_unchanged(self):
        self.run_pdf("Juniper Example.pdf", ["hello"])
        self.assertTrue(self.v("Resources/People/Juniper Example.md").is_file())
        entry = self.state[str(self.d / "gdrive/Work/Juniper Example.pdf")]
        # no default-name handling; "note" is now stored for every notebook (page-level dedupe)
        self.assertNotIn("heading", entry); self.assertNotIn("assets", entry)

    def test_names(self):
        for yes in ("Notepad2", "Notepad 3", "notepad", "Untitled (2)", "Note_4"):
            self.assertTrue(b.is_default_name(yes), yes)
        for no in ("Notes on AI", "Wren Example", "Notepad2 gardening"):
            self.assertFalse(b.is_default_name(no), no)


if __name__ == "__main__":
    unittest.main()
