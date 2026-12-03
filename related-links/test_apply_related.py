import os, shutil, tempfile, unittest
import apply_related as ar

NOTE = '---\ntitle: "A"\nsource: linkedin\ntype: link-post\nlink: https://x.org/a\ndate: 2026-10-01\nactions: [reacted]\ntags:\n  - t\nrelated:\nstatus: inbox\n---\n\n# A\n\nbody text stays\n'
PROPS = """# Proposed

## A
`Resources/LinkedIn Posts/Reading List/A.md`  (2026-10-01)

- 0.83  [[Resources/LinkedIn Posts/Reading List/B]]  _linkedin_ -- B
- 0.71  [[Resources/LinkedIn Posts/Activity/2026-W40#2026-09-30 — Jane]]  _linkedin_ -- 2026-W40
- 0.68  [[Resources/LinkedIn Posts/Reading List/C]]  _linkedin_ -- C
- 0.74  Zotero: A paper on things  zotero://select/library/items/ABC123
- 0.69  Zotero: Another paper  zotero://select/library/items/XYZ999
"""


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.b = tempfile.mkdtemp()
        p = os.path.join(self.d, "Resources/LinkedIn Posts/Reading List"); os.makedirs(p)
        self.f = os.path.join(p, "A.md"); open(self.f, "w").write(NOTE)

    def tearDown(self):
        shutil.rmtree(self.d); shutil.rmtree(self.b)

    def test_apply_threshold_additive_and_idempotent(self):
        props = ar.parse_proposals(PROPS)
        self.assertEqual(ar.apply(self.d, props, 0.70, self.b), (1, 3))
        t = open(self.f).read()
        self.assertIn('related:\n  - "[[Resources/LinkedIn Posts/Reading List/B]]"\n  - "[[Resources/LinkedIn Posts/Activity/2026-W40#2026-09-30 — Jane]]"\nrelated_zotero:\n  - "A paper on things -- zotero://select/library/items/ABC123"\nstatus: inbox', t)
        self.assertNotIn("[[Resources/LinkedIn Posts/Reading List/C]]", t)          # 0.68 is below the threshold
        self.assertTrue(t.endswith("# A\n\nbody text stays\n"))                      # body untouched
        self.assertEqual(ar.apply(self.d, props, 0.70, self.b), (0, 0))              # second run changes nothing
        self.assertTrue(os.path.exists(os.path.join(self.b, "Resources/LinkedIn Posts/Reading List/A.md")))
        self.assertEqual(open(os.path.join(self.b, "Resources/LinkedIn Posts/Reading List/A.md")).read(), NOTE)

    def test_demote_removes_only_proposed_low_links(self):
        open(self.f, "w").write(NOTE.replace("related:\n", 'related:\n  - "[[Mine]]"\n'))
        props = ar.parse_proposals(PROPS)
        ar.apply(self.d, props, 0.70, self.b)
        d, n = ar.demote(self.d, props, 0.75, self.b)
        t = open(self.f).read()
        self.assertEqual((d, n), (1, 2))                         # the 0.71 Activity link and the 0.74 Zotero item
        self.assertIn('  - "[[Mine]]"', t)                       # user-added link survives
        self.assertIn('Reading List/B]]"', t)                    # 0.83 stays
        self.assertNotIn("2026-W40", t); self.assertNotIn("ABC123", t)
        self.assertIn("related_zotero:\nstatus: inbox", t)      # emptied list is left as an empty key, not deleted
        self.assertEqual(ar.demote(self.d, props, 0.75, self.b), (0, 0))

    def test_keeps_existing_related_values(self):
        open(self.f, "w").write(NOTE.replace("related:\n", 'related:\n  - "[[Mine]]"\n'))
        ar.apply(self.d, ar.parse_proposals(PROPS), 0.70, self.b)
        t = open(self.f).read()
        self.assertIn('  - "[[Mine]]"\n  - "[[Resources/LinkedIn Posts/Reading List/B]]"', t)

    def test_review_note_and_apply_ticked(self):
        props = ar.parse_proposals(PROPS)
        n = ar.write_review(self.d, props, 0.66, 0.70, "Review/R.md")
        self.assertEqual(n, 2)                                                       # C (0.68) and the 0.69 Zotero item
        rp = os.path.join(self.d, "Review/R.md")
        txt = open(rp).read().replace("- [ ] 0.68", "- [x] 0.68")
        open(rp, "w").write(txt)
        self.assertEqual(ar.apply_ticked(self.d, "Review/R.md", self.b), (1, 1))
        self.assertIn('"[[Resources/LinkedIn Posts/Reading List/C]]"', open(self.f).read())
        self.assertNotIn("XYZ999", open(self.f).read())
        self.assertIn("- [x] (applied) 0.68", open(rp).read())


if __name__ == "__main__":
    unittest.main()
