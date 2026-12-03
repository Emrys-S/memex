import tempfile
import unittest
from pathlib import Path

import note_names as nn


def note(mid, sender, body, extra=""):
    ids = f'message_id: "{mid}"\n' if mid else ""
    return f'---\ntitle: "T"\nsender: "{sender}"\n{ids}---\n\n# T\n\n## Content\n\n{body}{extra}'


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, text):
        (self.d / f"{name}.md").write_text(text)

    def go(self, mid="<b@x>", sender="b@x.com", body="hello B"):
        stem, path, dup = nn.resolve(self.d, "2026-12-03 Welcome", mid, sender, body)
        self.assertEqual(path.name, f"{stem}.md")
        return stem, dup

    def test_free_name(self):
        self.assertEqual(self.go(), ("2026-12-03 Welcome", False))

    def test_other_publication_same_subject_gets_a_number(self):
        self.put("2026-12-03 Welcome", note("<a@x>", "a@x.com", "hello A"))
        self.assertEqual(self.go(), ("2026-12-03 Welcome (2)", False))

    def test_third_one(self):
        self.put("2026-12-03 Welcome", note("<a@x>", "a@x.com", "A"))
        self.put("2026-12-03 Welcome (2)", note("<c@x>", "c@x.com", "C"))
        self.assertEqual(self.go(), ("2026-12-03 Welcome (3)", False))

    def test_same_message_id_is_a_repeat(self):
        self.put("2026-12-03 Welcome", note("<b@x>", "b@x.com", "anything"))
        self.assertEqual(self.go(), ("2026-12-03 Welcome", True))

    def test_repeat_found_among_numbered_copies(self):
        self.put("2026-12-03 Welcome", note("<a@x>", "a@x.com", "A"))
        self.put("2026-12-03 Welcome (2)", note("<b@x>", "b@x.com", "hello B"))
        self.assertEqual(self.go(), ("2026-12-03 Welcome (2)", True))

    def test_old_note_without_id_same_sender_and_body(self):
        self.put("2026-12-03 Welcome", note("", "b@x.com", "hello B", "\n\n## [link](u)\n"))
        self.assertEqual(self.go(), ("2026-12-03 Welcome", True))

    def test_same_sender_different_body_is_new(self):
        self.put("2026-12-03 Welcome", note("", "b@x.com", "an earlier issue"))
        self.assertEqual(self.go(), ("2026-12-03 Welcome (2)", False))

    def test_empty_body_never_matches_on_body(self):
        self.put("2026-12-03 Welcome", note("<a@x>", "b@x.com", ""))
        self.assertEqual(self.go(body=""), ("2026-12-03 Welcome (2)", False))

    def test_id_quoted_in_body_does_not_count(self):
        self.put("2026-12-03 Welcome", note("<a@x>", "a@x.com", 'x\n---\nmessage_id: "<b@x>"'))
        self.assertEqual(self.go(), ("2026-12-03 Welcome (2)", False))

    def test_clean_id(self):
        self.assertEqual(nn.clean_id('<a"b@x>\r\n  c'), "<a'b@x> c")


if __name__ == "__main__":
    unittest.main()
