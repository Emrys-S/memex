import os, tempfile, unittest, json
import related_job as rj


class T(unittest.TestCase):
    def test_plan_splits_by_threshold_and_floor(self):
        rec = {"vault": [(0.83, "A"), (0.75, "B"), (0.70, "C"), (0.60, "D")], "zotero": [(0.80, "Z1", "zotero://x/1"), (0.68, "Z2", "zotero://x/2")]}
        hi, lo = rj.plan(rec, set(), 0.75, 0.66)
        self.assertEqual([t for _s, t in hi["vault"]], ["A", "B"])
        self.assertEqual([t for _s, t in lo["vault"]], ["C"])
        self.assertEqual([u for _s, _t, u in hi["zotero"]], ["zotero://x/1"])
        self.assertEqual([u for _s, _t, u in lo["zotero"]], ["zotero://x/2"])

    def test_review_lines_roundtrip_keys(self):
        lines = rj.review_lines("P/N.md", {"vault": [(0.70, "T1")], "zotero": [(0.69, "Paper", "zotero://x/9")]})
        self.assertEqual(lines[0], "- [ ] 0.70 [[T1]] <!--v|P/N.md|T1-->")
        self.assertEqual(rj.review_keys("\n".join(lines)), {"P/N.md|T1", "P/N.md|zotero://x/9"})

    def test_update_review_drops_applied_keeps_unticked_and_appends(self):
        old = rj.REVIEW_HEAD.format(floor=0.66, thr=0.75) + "\n## [[P/Old]]\n\n- [x] (applied) 0.71 [[T]] <!--v|P/Old.md|T-->\n- [ ] 0.69 [[U]] <!--v|P/Old.md|U-->\n\n## [[P/Gone]]\n\n- [x] (applied) 0.70 [[V]] <!--v|P/Gone.md|V-->\n"
        new = rj.update_review(old, {"P/Old.md": ["- [ ] 0.72 [[W]] <!--v|P/Old.md|W-->"], "P/New.md": ["- [ ] 0.68 [[X]] <!--v|P/New.md|X-->"]}, 0.75, 0.66)
        self.assertNotIn("(applied)", new)
        self.assertNotIn("P/Gone", new)                                   # heading with only applied lines disappears
        self.assertIn("## [[P/New]]", new)
        sec = new.split("## [[P/Old]]")[1].split("## [[")[0]
        self.assertLess(sec.index("[[W]]"), sec.index("[[U]]"))           # sorted by score within a note
        self.assertEqual(rj.update_review(new, {}, 0.75, 0.66), new)      # idempotent

    def test_seed_marks_done_and_seen(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "proposals.md")
        open(p, "w").write("# x\n\n## A\n`Resources/LinkedIn Posts/Reading List/A.md`  (2026-10-01)\n\n- 0.83  [[B]]  _linkedin_ -- B\n- 0.74  Zotero: Paper  zotero://select/library/items/Z\n")
        st = {"seen": [], "done": {}}
        n, k = rj.seed(d, st, p)
        self.assertEqual((n, k), (1, 2))
        self.assertIn("Resources/LinkedIn Posts/Reading List/A.md", st["done"])
        self.assertIn("Resources/LinkedIn Posts/Reading List/A.md|B", st["seen"])


if __name__ == "__main__":
    unittest.main()
