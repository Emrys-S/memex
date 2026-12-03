import json, os, shutil, tempfile, unittest
import memex_lint as ml

SCHEMA = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.json")))


def w(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write(text)


GOOD = ('---\ntitle: "A"\nsource: linkedin\ntype: link-post\nauthor: "[[Resources/People/Jane]]"\nlink: https://x.org/a/b\n'
        'date: 2026-10-01\nactions: [reacted]\ntags:\n  - t\nrelated:\nstatus: inbox\n---\n\n## Summary\n\nok\n')


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        w(self.d, "Resources/People/Jane.md", '---\ntitle: "Jane"\ntype: person\ntags:\n  - person\n---\n')

    def tearDown(self):
        shutil.rmtree(self.d)

    def rules(self, **kw):
        f, _ = ml.lint(self.d, SCHEMA, **kw)
        return sorted((x.rule, os.path.basename(x.path)) for x in f)

    def test_clean_vault_has_no_findings(self):
        w(self.d, "Resources/LinkedIn Posts/Reading List/A.md", GOOD)
        self.assertEqual(self.rules(), [])

    def test_missing_field_bad_enum_bad_date(self):
        bad = GOOD.replace("actions: [reacted]", "actions: [zapped]").replace("date: 2026-10-01", "date: 2026-13-45").replace("status: inbox\n", "")
        w(self.d, "Resources/LinkedIn Posts/Reading List/B.md", bad)
        r = [x[0] for x in self.rules()]
        self.assertIn("E004", r); self.assertIn("E005", r); self.assertIn("E003", r)

    def test_bare_domain_link_and_missing_body_sections(self):
        w(self.d, "Resources/LinkedIn Posts/Reading List/C.md", GOOD.replace("https://x.org/a/b", "https://x.org").replace("## Summary", "## Other"))
        r = [x[0] for x in self.rules()]
        self.assertIn("W002", r); self.assertIn("W003", r)

    def test_no_frontmatter_in_managed_folder_but_not_elsewhere(self):
        w(self.d, "Resources/People/Stub.md", "just text\n")
        w(self.d, "Projects/Free.md", "just text\n")
        self.assertEqual(self.rules(), [("E001", "Stub.md")])

    def test_legacy_missing_type_is_a_warning_not_an_error(self):
        w(self.d, "Inbox/Boox notes/n.md", "---\ntitle: n\nsource: boox\ndate: 2026-06-28\ntags:\nstatus: inbox\n---\n")
        r = self.rules()
        self.assertIn(("W001", "n.md"), r)
        self.assertFalse([x for x in r if x[0].startswith("E")])

    def test_wrong_type_for_folder_and_unknown_type_elsewhere(self):
        w(self.d, "Resources/People/Odd.md", '---\ntitle: "Odd"\ntype: dashboard\ntags:\n  - x\n---\n')
        w(self.d, "Projects/X.md", "---\ntype: weird-thing\n---\n")
        self.assertEqual(self.rules(), [("E002", "Odd.md"), ("W007", "X.md")])

    def test_activity_log_week_and_duplicate_headings(self):
        w(self.d, "Resources/LinkedIn Posts/Activity/2026-W41.md",
          "---\nsource: linkedin\ntype: activity-log\nweek: 2026-W42\n---\n\n## 2026-10-07 — A\n\nx\n\n## 2026-10-07 — A\n\ny\n")
        r = [x[0] for x in self.rules()]
        self.assertIn("E007", r); self.assertIn("E006", r)

    def test_duplicate_link_and_missing_author_note_only_for_linkedin(self):
        w(self.d, "Resources/LinkedIn Posts/Reading List/A.md", GOOD)
        w(self.d, "Resources/LinkedIn Posts/Reading List/A2.md", GOOD.replace("Jane", "Nobody"))
        w(self.d, "Resources/Bluesky/Reading List/B.md", GOOD.replace("linkedin", "bluesky").replace("Jane", "Nobody").replace("https://x.org/a/b", "https://y.org/q"))
        r = self.rules()
        self.assertEqual([x for x in r if x[0] == "W005"], [("W005", "A.md"), ("W005", "A2.md")])
        self.assertEqual([x for x in r if x[0] == "W006"], [("W006", "A2.md")])

    def test_unclosed_frontmatter(self):
        w(self.d, "Resources/People/Broken.md", "---\ntitle: x\nno end\n")
        self.assertEqual(self.rules(), [("E008", "Broken.md")])


if __name__ == "__main__":
    unittest.main()
