"""Tests for idempotent Boox imports (page_ledger.py) and the dry-run duplicate finder (find_duplicates.py).
All titles and page text are made up. Run: python3 -m unittest -v test_dedupe"""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import find_duplicates as fd
import page_ledger as pl

INBOX = "Inbox/Boox notes"


def note_text(title, date, body, embed=None, callout=True):
    fm = f'---\ntitle: "{title}"\nsource: boox\ntype: boox-note\ndate: {date}\ntime: 10:00\nstatus: inbox\n---\n\n'
    img = ""
    if embed and callout:
        return fm + f"# {title}\n\n{body}\n\n> [!note]- Handwritten original\n> ![[{embed}]]\n"
    if embed:
        img = f"![[{embed}]]\n\n"
    return fm + f"# {title}\n\n{img}{body}\n"


class FakeImporter:
    """Stands in for boox_to_obsidian.py's write path: one page -> one note, named by the current `scheme`."""

    def __init__(self, vault: Path, ledger_path: Path):
        self.vault, self.ledger_path = vault, ledger_path
        self.log = []

    def name_for(self, page, scheme):
        t = page["title"]
        return {"plain": t, "dated": f"{page['date']}-{t}", "scoped": f"{page['scope']}-{t}"}[scheme] + ".md"

    def run(self, pages, scheme="plain"):
        ledger = pl.Ledger(self.ledger_path)
        for page in pages:
            proposed = self.vault / INBOX / page.get("folder", "") / self.name_for(page, scheme)
            plan = pl.plan_page(ledger, self.vault, proposed, title=page["title"], transcription=page["text"],
                                notebook_id=page.get("id"), page_no=page.get("page"),
                                image_path=page.get("image"), inbox=self.vault / INBOX)
            self.log.append((page["title"], plan.action, plan.path))
            if plan.action == "skip":
                continue
            plan.path.parent.mkdir(parents=True, exist_ok=True)
            plan.path.write_text(note_text(page["title"], page["date"], page["text"]))
            pl.remember(ledger, self.vault, plan, title=page["title"], transcription=page["text"],
                        notebook_id=page.get("id"), page_no=page.get("page"), image_path=page.get("image"))
        ledger.save()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.vault = self.d / "vault"
        (self.vault / INBOX / "assets").mkdir(parents=True)
        self.export = self.d / "export"
        self.export.mkdir()
        self.imp = FakeImporter(self.vault, self.d / "data" / "boox_pages.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def image(self, name, content):
        p = self.export / name
        p.write_bytes(content)
        return p

    def notes(self):
        return sorted(p.relative_to(self.vault / INBOX).as_posix() for p in pl.iter_inbox_notes(self.vault / INBOX))

    def write_note(self, rel, text, mtime=None):
        p = self.vault / INBOX / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if mtime:
            os.utime(p, (mtime, mtime))
        return p


class TestNamesAndText(unittest.TestCase):
    def test_canonical_title_strips_every_naming_scheme(self):
        for name in ("Garden Plan.md", "2026-03-04-Garden Plan.md", "Work-Garden Plan.md",
                     "Personal-Garden Plan.md", "2026-03-04-Work-Garden Plan.md", "work_garden plan"):
            self.assertEqual(pl.canonical_title(name), "garden plan", name)

    def test_canonical_title_keeps_titles_that_only_look_like_prefixes(self):
        self.assertEqual(pl.canonical_title("Workshop ideas.md"), "workshop ideas")
        self.assertEqual(pl.canonical_title("2026 goals.md"), "2026 goals")

    def test_trivial_pages(self):
        for text in ("", "   \n\n", "Test", "test", "TEST 2", "Test 2.", "# Test\n", "- test 3", "Test\nTest 2",
                     "The page is blank.", "[blank page]", "(Blank)", "No handwritten text.",
                     "There is no handwritten text on this page.", "---\n\n---", None):
            self.assertTrue(pl.is_trivial_transcription(text), repr(text))

    def test_heading_that_repeats_the_title_does_not_count_as_content(self):
        self.assertTrue(pl.is_trivial_transcription("# Scratch Pad\n\nTest 2", title="Scratch Pad"))

    def test_real_pages_are_not_trivial(self):
        for text in ("Testing the pilot with two teams", "test results due Friday", "Diagram: a box and arrow",
                     "Test\nCall the plumber", "Blank forms to print", "T: buy stamps"):
            self.assertFalse(pl.is_trivial_transcription(text), repr(text))

    def test_similarity_tolerates_small_ocr_differences(self):
        a = "- Pack the boxes\n- Project - 3rd week\n- 10-20 May - Lisbon\n- List of things to sell"
        b = "- Pack the boxes\n- Prajet - 3rd week\n- 10-20 May - Lisbn\n- List of things to sell"
        self.assertGreaterEqual(pl.similarity(a, b), pl.ADOPT_SIMILARITY)
        self.assertLess(pl.similarity(a, "Agenda for the board meeting and budget"), 0.3)


class TestIdempotentImport(Base):
    def pages(self):
        return [
            {"title": "Garden Plan", "date": "2026-03-04", "scope": "Personal", "id": "nb-111", "page": 1,
             "image": self.image("g1.png", b"garden-page-1"), "text": "- Tomatoes by the fence\n- Order seeds"},
            {"title": "Reading List", "date": "2026-03-05", "scope": "Work", "id": "nb-222", "page": 1,
             "image": self.image("r1.png", b"reading-page-1"), "text": "- A book on rivers\n- Two essays on maps"},
        ]

    def test_rerun_of_same_export_creates_no_new_files(self):
        pages = self.pages()
        self.imp.run(pages)
        first = self.notes()
        self.imp.run(pages)
        self.imp.run(pages)
        self.assertEqual(self.notes(), first)
        self.assertEqual(len(first), 2)
        self.assertEqual([a for _, a, _ in self.imp.log[2:]], ["update"] * 4)

    def test_naming_scheme_change_updates_the_existing_note(self):
        pages = self.pages()
        self.imp.run(pages, scheme="dated")
        before = self.notes()
        for scheme in ("plain", "scoped", "dated"):
            self.imp.run(pages, scheme=scheme)
        self.assertEqual(self.notes(), before)
        self.assertEqual(before, ["2026-03-04-Garden Plan.md", "2026-03-05-Reading List.md"])

    def test_scheme_change_with_reocr_still_matches_by_page_key(self):
        pages = self.pages()
        self.imp.run(pages, scheme="plain")
        pages[0]["text"] = "- Tomatos by the fence\n- Order sedes"     # new OCR run, and a re-rendered image
        pages[0]["image"] = self.image("g1b.png", b"garden-page-1-rerendered")
        self.imp.run(pages, scheme="scoped")
        self.assertEqual(self.notes(), ["Garden Plan.md", "Reading List.md"])
        self.assertIn("Tomatos", (self.vault / INBOX / "Garden Plan.md").read_text())   # updated in place

    def test_same_page_under_another_notebook_name_is_one_note(self):
        img = self.image("same.png", b"identical-page")
        a = {"title": "Scratch One", "date": "2026-03-06", "scope": "Work", "id": "nb-333", "page": 1,
             "image": img, "text": "- Budget lines\n- Staff plan"}
        b = dict(a, title="Team Notes", id="nb-444")
        self.imp.run([a], scheme="scoped")
        self.imp.run([b], scheme="scoped")
        self.assertEqual(self.notes(), ["Work-Scratch One.md"])

    def test_identical_text_without_image_or_id_is_one_note(self):
        a = {"title": "Scratch One", "date": "2026-03-06", "scope": "Work", "text": "- Budget lines\n- Staff plan"}
        self.imp.run([a, dict(a, title="Team Notes")])
        self.assertEqual(self.notes(), ["Scratch One.md"])

    def test_test_only_and_blank_pages_are_skipped(self):
        pages = [{"title": "Scratch", "date": "2026-03-07", "scope": "Work", "id": "nb-5", "page": n, "text": t}
                 for n, t in enumerate(["Test", "test 2", "", "The page is blank."], 1)]
        self.imp.run(pages)
        self.assertEqual(self.notes(), [])
        self.assertEqual({a for _, a, _ in self.imp.log}, {"skip"})
        self.assertEqual(json.loads(self.imp.ledger_path.read_text())["pages"], [])

    def test_legacy_notes_without_ledger_are_adopted(self):
        # written by older runs, before any ledger: two copies of one page, slightly different OCR
        self.write_note("2026-02-01-Trip Plan.md", note_text("Trip Plan", "2026-02-01",
                        "- Pack the boxes\n- Prayet - 3rd week\n- 10-20 May - Lisn\n- List of things to sell"))
        self.write_note("Meetings & events/Board Prep.md", note_text("Board Prep", "2026-02-02",
                        "- Slides for item 4\n- Ask about the audit"))
        page = {"title": "Trip Plan", "date": "2026-03-01", "scope": "Personal", "id": "nb-9", "page": 1,
                "text": "- Pack the boxes\n- Project - 3rd week\n- 10-20 May - Lisbon\n- List of things to sell"}
        board = {"title": "Board Prep", "date": "2026-03-01", "scope": "Work", "id": "nb-10", "page": 1,
                 "text": "- Slides for item 4\n- Ask about the audit"}
        self.imp.run([page, board], scheme="scoped")
        self.assertEqual(self.notes(), ["2026-02-01-Trip Plan.md", "Meetings & events/Board Prep.md"])
        self.assertEqual([a for _, a, _ in self.imp.log], ["adopt", "adopt"])
        self.imp.run([page, board], scheme="plain")                      # now found through the ledger
        self.assertEqual([a for _, a, _ in self.imp.log[2:]], ["update", "update"])

    def test_different_page_with_same_title_is_not_adopted_into_another(self):
        self.write_note("Notebook.md", note_text("Notebook", "2026-02-01", "- Plumbing quote\n- Paint colours"))
        page = {"title": "Notebook", "date": "2026-03-01", "scope": "Work", "id": "nb-7", "page": 2,
                "text": "Minutes of the steering group: three decisions on the pilot timeline"}
        plan = pl.plan_page(pl.Ledger(self.imp.ledger_path), self.vault, self.vault / INBOX / "Work-Notebook.md",
                            title=page["title"], transcription=page["text"], notebook_id="nb-7", page_no=2,
                            inbox=self.vault / INBOX)
        self.assertEqual(plan.action, "create")

    def test_ledger_entry_whose_note_was_removed_falls_through(self):
        pages = self.pages()[:1]
        self.imp.run(pages)
        (self.vault / INBOX / "Garden Plan.md").unlink()
        self.imp.run(pages, scheme="dated")
        self.assertEqual(self.notes(), ["2026-03-04-Garden Plan.md"])
        entries = json.loads(self.imp.ledger_path.read_text())["pages"]
        self.assertEqual([e["note"] for e in entries], [f"{INBOX}/2026-03-04-Garden Plan.md"])  # merged, not added

    def test_ledger_survives_reload_and_is_valid_json(self):
        self.imp.run(self.pages())
        data = json.loads(self.imp.ledger_path.read_text())
        self.assertEqual(data["version"], pl.LEDGER_VERSION)
        self.assertEqual({e["page_key"] for e in data["pages"]}, {"nb-111#p1", "nb-222#p1"})
        self.assertEqual(list(self.imp.ledger_path.parent.glob("*.tmp")), [])


class TestFindDuplicates(Base):
    def build(self):
        body = "- Pack the boxes\n- Project - 3rd week\n- 10-20 May - Lisbon\n- List of things to sell"
        self.write_note("Trip Plan.md", note_text("Trip Plan", "2026-03-01", body,
                        embed="assets/Trip Plan/Trip Plan-p1.jpg"))
        self.write_note("2026-02-01-Trip Plan.md", note_text("Trip Plan", "2026-02-01", body.replace("Project", "Prayet")))
        self.write_note("2026-02-10-Trip Plan.md", note_text("Trip Plan", "2026-02-10", body.replace("Lisbon", "Lisbn"),
                        embed="assets/2026-02-10-Trip Plan/2026-02-10-Trip Plan-p1.jpg", callout=False))
        same = "- Budget lines\n- Staff plan\n- Hiring timeline"
        self.write_note("Work-Scratch One.md", note_text("Scratch One", "2026-03-02", same))
        self.write_note("Work-Team Notes.md", note_text("Team Notes", "2026-03-03", same))
        self.write_note("Meetings & events/Board Prep.md", note_text("Board Prep", "2026-02-02", "- Slides for item 4"))
        self.write_note("Meetings & events/2026-01-05-Board Prep.md",
                        note_text("Board Prep", "2026-01-05", "- Slides for item 4"))
        self.write_note("Notebook.md", note_text("Notebook", "2026-02-01", "- Plumbing quote\n- Paint colours"))
        self.write_note("2026-03-01-Notebook.md", note_text("Notebook", "2026-03-01", "Minutes of the steering group"))
        self.write_note("Scratch.md", note_text("Scratch", "2026-03-04", "Test 2"))
        self.write_note("Empty.md", note_text("Empty", "2026-03-04", ""))
        (self.vault / INBOX / "assets" / "Trip Plan").mkdir()
        (self.vault / INBOX / "assets" / "Trip Plan" / "stray.md").write_text("not a note")

    def test_groups_and_keepers(self):
        self.build()
        r = fd.report(self.vault / INBOX)
        groups = {g["keep"]: g["would_remove"] for g in r["duplicate_groups"]}
        self.assertEqual(groups, {
            "Trip Plan.md": ["2026-02-01-Trip Plan.md", "2026-02-10-Trip Plan.md"],   # newest with image
            "Work-Team Notes.md": ["Work-Scratch One.md"],                            # identical text, newest
            "Meetings & events/Board Prep.md": ["Meetings & events/2026-01-05-Board Prep.md"],
        })
        self.assertEqual(r["test_or_blank"], ["Empty.md", "Scratch.md"])
        self.assertEqual(r["notes_scanned"], 11)                                     # assets/ is ignored

    def test_image_beats_newer_copy_without_image(self):
        body = "- Pack the boxes\n- List of things to sell\n- Call the movers"
        self.write_note("2026-01-01-Trip Plan.md", note_text("Trip Plan", "2026-01-01", body, embed="assets/x/x-p1.jpg"))
        self.write_note("2026-05-01-Trip Plan.md", note_text("Trip Plan", "2026-05-01", body))
        g = fd.report(self.vault / INBOX)["duplicate_groups"]
        self.assertEqual(g[0]["keep"], "2026-01-01-Trip Plan.md")

    def test_dry_run_changes_nothing(self):
        self.build()
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.vault.rglob("*") if p.is_file()}
        before = snapshot()
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(fd.main([str(self.vault / INBOX)]), 0)
            self.assertEqual(fd.main([str(self.vault / INBOX), "--json"]), 0)
        self.assertEqual(snapshot(), before)
        self.assertIn("DRY RUN", buf.getvalue())
        self.assertIn("remove 2026-02-01-Trip Plan.md", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
