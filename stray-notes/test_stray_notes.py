import os, shutil, tempfile, time, unittest
import stray_notes as sn

OLD = time.time() - 2 * 86400


class T(unittest.TestCase):
    def setUp(self):
        self.v = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.v, "Resources/People"))
        self.person("Concordia AI 安远AI")
        self.person("Claire Melamed")

    def tearDown(self):
        shutil.rmtree(self.v)

    def person(self, name):
        open(os.path.join(self.v, "Resources/People", name + ".md"), "w").write("# %s\n" % name)

    def note(self, rel, body="some notes\n"):
        p = os.path.join(self.v, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(body)
        os.utime(p, (OLD, OLD))
        return p

    def scan(self):
        props, other, secret = sn.scan(self.v)
        by = {p["file"][:-3]: p for p in props}
        return by, {p["file"][:-3] for p in other}, {p["file"][:-3] for p in secret}

    def test_former_misfiles_are_not_people(self):
        for t in ("Thanksgiving Dinner 2026", "German DPR", "Canadians"):
            self.note(t + ".md")
        by, _, _ = self.scan()
        self.assertEqual(by["Thanksgiving Dinner 2026"]["action"], "move")
        self.assertEqual(by["Thanksgiving Dinner 2026"]["target"], "Personal/Thanksgiving Dinner 2026")
        for t in ("German DPR", "Canadians"):
            self.assertEqual(by[t]["action"], "move")
            self.assertRegex(by[t]["target"], r"^Resources/Meeting Notes/\d{4}-\d{2}-\d{2} %s$" % t)

    def test_people_still_proposed(self):
        for t in ("Pallavi Sharma", "Concordia", "Claire Melamed", "Uma Kalkar 1"):
            self.note(t + ".md")
        by, _, _ = self.scan()
        self.assertEqual(by["Pallavi Sharma"]["action"], "append")
        self.assertEqual(by["Concordia"]["target"], "Concordia AI 安远AI")
        self.assertEqual(by["Claire Melamed"]["note"], "existing person note")
        self.assertEqual(by["Uma Kalkar 1"]["target"], "Uma Kalkar")      # duplicate suffix still stripped

    def test_routes_for_real_loose_notes(self):
        want = {
            "Task Dashboard": "Projects/Tasks", "Marvin Keyboard": "Projects/Second Brain",
            "UNU Pillar Talking Points": "Projects/UNU/Pillar", "Pillar video notes": "Projects/UNU/Pillar",
            "Speaking notes - Three rooms, one problem - agentic trust and UN governance": "Projects/UNU/Talks",
            "Backup notes for Q&A agentic trust and UN governance": "Projects/UNU/Talks",
            "Lines on AI and Digital Governance": "Projects/UNU/Talks",
            "Concept notes": "Projects/Project Ideas", "AI Governance Platform": "Projects/Project Ideas",
            "Additional refs": "Projects/Writing", "Lights to get": "Personal", "Domestic Admin": "Personal",
        }
        for t in want:
            self.note(t + ".md")
        self.note("UNU Team meeting.md")
        self.note("Post UNGA Reflection.md")
        by, other, _ = self.scan()
        for t, folder in want.items():
            self.assertEqual(by[t]["target"], "%s/%s" % (folder, t), t)
        self.assertRegex(by["UNU Team meeting"]["target"], r"^Resources/Meeting Notes/\d{4}-\d{2}-\d{2} UNU Team meeting$")
        self.assertIn("Post UNGA Reflection", other)                    # no rule: left for a person to file

    def test_sensitive_never_proposed(self):
        self.note("US Visa Service.md", "- maiden name: X\n")
        self.note("Emrys G4.md", "A1234567\nExpiry Date: 01.01.2030\n")
        self.note("Inbox/Long talk.md", "talking about visa policy " * 100)   # long note: body not checked
        by, other, secret = self.scan()
        self.assertEqual(secret, {"US Visa Service", "Emrys G4"})
        self.assertNotIn("US Visa Service", by)
        text = sn.render_review(*sn.scan(self.v))
        self.assertIn("## Move to your password manager", text)
        self.assertNotIn("A1234567", text)

    def test_apply_move_rename_and_link_guard(self):
        self.note("Canadians.md", "Global Affairs\n")
        self.note("German DPR.md", "Florian\n")
        self.note("Daily/2026-11-20.md", "met the [[German DPR|Germans]]\n")
        props, other, secret = sn.scan(self.v)
        rp = os.path.join(self.v, sn.REVIEW_REL)
        os.makedirs(os.path.dirname(rp))
        open(rp, "w").write(sn.render_review(props, other, secret).replace("- [ ]", "- [x]"))
        done = sn.apply_ticked(self.v)
        self.assertEqual(len(done), 2)
        md = os.path.join(self.v, "Resources/Meeting Notes")
        names = sorted(os.listdir(md))
        self.assertTrue(names[0].endswith(" Canadians.md"))           # renamed with its date
        self.assertEqual(names[1], "German DPR.md")                    # linked, so name kept
        self.assertIn("kept the name", " ".join(done))
        self.assertFalse(os.path.exists(os.path.join(self.v, "Canadians.md")))
        self.assertEqual(sn.apply_ticked(self.v), [])                  # second run does nothing

    def test_edited_target_and_empty_stub(self):
        self.note("Additional refs.md", "Sen 1999\n")
        self.note("Projects/Writing/UNDP/Refs.md", "")                 # stub made by clicking a link
        props, other, secret = sn.scan(self.v)
        rp = os.path.join(self.v, sn.REVIEW_REL)
        os.makedirs(os.path.dirname(rp))
        text = sn.render_review(props, other, secret)
        text = text.replace("`Projects/Writing/Additional refs`", "`Projects/Writing/UNDP/Refs`").replace("- [ ]", "- [x]")
        open(rp, "w").write(text)
        sn.apply_ticked(self.v)
        self.assertEqual(open(os.path.join(self.v, "Projects/Writing/UNDP/Refs.md")).read(), "Sen 1999\n")

    def test_target_outside_vault_refused(self):
        self.note("Concept notes.md")
        self.assertTrue(sn.apply_one(self.v, "move", "Concept notes.md", "../escape").startswith("refused"))
        self.assertTrue(os.path.exists(os.path.join(self.v, "Concept notes.md")))

    def test_merge_keeps_edited_move_line(self):
        self.note("Concept notes.md")
        new = sn.render_review(*sn.scan(self.v))
        old = new.replace("`Projects/Project Ideas/Concept notes`", "`Projects/UNU/Concept notes`")
        self.assertIn("`Projects/UNU/Concept notes`", sn.merge_review(old, new))


if __name__ == "__main__":
    unittest.main()
