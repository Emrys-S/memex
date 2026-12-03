import unittest
import backfill_type as bt

class T(unittest.TestCase):
    def test_inserts_after_source(self):
        t = '---\ntitle: "x"\nsource: boox\ndate: 2026-06-28\n---\n\nbody\n'
        self.assertEqual(bt.add_type(t, "boox-note"), '---\ntitle: "x"\nsource: boox\ntype: boox-note\ndate: 2026-06-28\n---\n\nbody\n')
    def test_after_title_when_no_source_and_first_when_neither(self):
        self.assertIn('title: a\ntype: newsletter\n', bt.add_type('---\ntitle: a\ndate: 2026-01-01\n---\n', "newsletter"))
        self.assertTrue(bt.add_type('---\ndate: 2026-01-01\n---\n', "newsletter").startswith('---\ntype: newsletter\ndate'))
    def test_noop_when_type_present_or_no_frontmatter(self):
        self.assertIsNone(bt.add_type('---\ntitle: a\ntype: other\n---\n', "boox-note"))
        self.assertIsNone(bt.add_type('no frontmatter\n', "boox-note"))
    def test_empty_type_placeholder_replaced(self):
        out = bt.add_type('---\ntitle: a\nsource: boox\ntype:\n---\n', "boox-note")
        self.assertEqual(out.count("type:"), 1); self.assertIn("type: boox-note", out)
    def test_body_dashes_untouched(self):
        t = '---\nsource: boox\n---\n\ntext\n\n---\n\nmore\n'
        self.assertTrue(bt.add_type(t, "boox-note").endswith('text\n\n---\n\nmore\n'))

if __name__ == "__main__":
    unittest.main()
