import os, shutil, tempfile, time, unittest
import stray_notes as sn

OLD = time.time() - 2 * 86400


class T(unittest.TestCase):
    def setUp(self):
        self.v = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.v, "Resources/People"))
        self.person("Northwind AI 北风AI")
        self.person("Sam Okafor")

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
        for t in ("Birthday Dinner 2025", "Ruritania DPR", "Freedonians"):
            self.note(t + ".md")
        by, _, _ = self.scan()
        self.assertEqual(by["Birthday Dinner 2025"]["action"], "move")
        self.assertEqual(by["Birthday Dinner 2025"]["target"], "Personal/Birthday Dinner 2025")
        for t in ("Ruritania DPR", "Freedonians"):
            self.assertEqual(by[t]["action"], "move")
            self.assertRegex(by[t]["target"], r"^Resources/Meeting Notes/\d{4}-\d{2}-\d{2} %s$" % t)

    def test_people_still_proposed(self):
        for t in ("Alex Rivera", "Northwind", "Sam Okafor", "Robin Hale 1"):
            self.note(t + ".md")
        by, _, _ = self.scan()
        self.assertEqual(by["Alex Rivera"]["action"], "append")
        self.assertEqual(by["Northwind"]["target"], "Northwind AI 北风AI")
        self.assertEqual(by["Sam Okafor"]["note"], "existing person note")
        self.assertEqual(by["Robin Hale 1"]["target"], "Robin Hale")      # duplicate suffix still stripped

    def test_routes_for_real_loose_notes(self):
        want = {
            "Task Dashboard": "Projects/Tasks", "Editor Keyboard": "Projects/Second Brain",
            "Research Pillar Talking Points": "Projects/UNU/Pillar", "Pillar video notes": "Projects/UNU/Pillar",
            "Speaking notes - panel on data trusts": "Projects/UNU/Talks",
            "Backup notes for Q&A on data trusts": "Projects/UNU/Talks",
            "Lines on open standards": "Projects/UNU/Talks",
            "Concept notes": "Projects/Project Ideas", "AI Tools Platform": "Projects/Project Ideas",
            "Additional refs": "Projects/Writing", "Lamps to get": "Personal", "Household admin": "Personal",
        }
        for t in want:
            self.note(t + ".md")
        self.note("Orbit team meeting.md")
        self.note("Winter Reflection.md")
        by, other, _ = self.scan()
        for t, folder in want.items():
            self.assertEqual(by[t]["target"], "%s/%s" % (folder, t), t)
        self.assertRegex(by["Orbit team meeting"]["target"], r"^Resources/Meeting Notes/\d{4}-\d{2}-\d{2} Orbit team meeting$")
        self.assertIn("Winter Reflection", other)                    # no rule: left for a person to file

    def test_sensitive_never_proposed(self):
        self.note("Visa appointment.md", "- maiden name: X\n")
        self.note("Card details.md", "X0000000\nExpiry Date: 01.01.2030\n")
        self.note("Inbox/Long talk.md", "talking about visa policy " * 100)   # long note: body not checked
        by, other, secret = self.scan()
        self.assertEqual(secret, {"Visa appointment", "Card details"})
        self.assertNotIn("Visa appointment", by)
        text = sn.render_review(*sn.scan(self.v))
        self.assertIn("## Move to your password manager", text)
        self.assertNotIn("X0000000", text)

    def test_apply_move_rename_and_link_guard(self):
        self.note("Freedonians.md", "Foreign ministry\n")
        self.note("Ruritania DPR.md", "Delegation\n")
        self.note("Daily/2026-11-20.md", "met the [[Ruritania DPR|them]]\n")
        props, other, secret = sn.scan(self.v)
        rp = os.path.join(self.v, sn.REVIEW_REL)
        os.makedirs(os.path.dirname(rp))
        open(rp, "w").write(sn.render_review(props, other, secret).replace("- [ ]", "- [x]"))
        done = sn.apply_ticked(self.v)
        self.assertEqual(len(done), 2)
        md = os.path.join(self.v, "Resources/Meeting Notes")
        names = sorted(os.listdir(md))
        self.assertTrue(names[0].endswith(" Freedonians.md"))           # renamed with its date
        self.assertEqual(names[1], "Ruritania DPR.md")                    # linked, so name kept
        self.assertIn("kept the name", " ".join(done))
        self.assertFalse(os.path.exists(os.path.join(self.v, "Freedonians.md")))
        self.assertEqual(sn.apply_ticked(self.v), [])                  # second run does nothing

    def test_edited_target_and_empty_stub(self):
        self.note("Additional refs.md", "Doe 2020\n")
        self.note("Projects/Writing/Report/Refs.md", "")                 # stub made by clicking a link
        props, other, secret = sn.scan(self.v)
        rp = os.path.join(self.v, sn.REVIEW_REL)
        os.makedirs(os.path.dirname(rp))
        text = sn.render_review(props, other, secret)
        text = text.replace("`Projects/Writing/Additional refs`", "`Projects/Writing/Report/Refs`").replace("- [ ]", "- [x]")
        open(rp, "w").write(text)
        sn.apply_ticked(self.v)
        self.assertEqual(open(os.path.join(self.v, "Projects/Writing/Report/Refs.md")).read(), "Doe 2020\n")

    def test_target_outside_vault_refused(self):
        self.note("Concept notes.md")
        self.assertTrue(sn.apply_one(self.v, "move", "Concept notes.md", "../escape").startswith("refused"))
        self.assertTrue(os.path.exists(os.path.join(self.v, "Concept notes.md")))

    def projects(self, *folders):
        for f in folders:
            self.note(os.path.join("Projects", f, "x.md"))

    def test_project_name_match(self):
        self.projects("Assignments/KPX", "Orbit", "TUA", "HAR/HAR 2026", "AI", "Writing/Previous versions",
                      "Open Data Lab", "Assignments/QRS", "Old/QRS")
        for t in ("KPX Summary", "Open Data Lab budget", "Orbit team meeting", "AI Tools Platform",
                  "Situation report", "Sharp thoughts", "QRS follow-up", "AI and society", "Intro"):
            self.note(t + ".md")
        by, other, _ = self.scan()
        self.assertEqual(by["KPX Summary"]["target"], "Projects/Assignments/KPX/KPX Summary")
        self.assertEqual(by["KPX Summary"]["note"], "title names project folder KPX")
        self.assertEqual(by["Open Data Lab budget"]["target"], "Projects/Open Data Lab/Open Data Lab budget")
        self.assertRegex(by["Orbit team meeting"]["target"], r"^Resources/Meeting Notes/")   # ROUTES rule wins over project
        self.assertEqual(by["AI Tools Platform"]["target"], "Projects/Project Ideas/AI Tools Platform")
        # 'Situation' is not TUA, 'Sharp' is not HAR, QRS is two folders, AI is generic, Intro matches nothing
        self.assertTrue({"Situation report", "Sharp thoughts", "QRS follow-up", "AI and society", "Intro"} <= other)

    def test_project_ignored_for_sensitive(self):
        self.projects("Orbit")
        self.note("Orbit password.md", "x\n")
        _, _, secret = self.scan()
        self.assertEqual(secret, {"Orbit password"})

    def test_merge_keeps_edited_move_line(self):
        self.note("Concept notes.md")
        new = sn.render_review(*sn.scan(self.v))
        old = new.replace("`Projects/Project Ideas/Concept notes`", "`Projects/Orbit/Concept notes`")
        self.assertIn("`Projects/Orbit/Concept notes`", sn.merge_review(old, new))


if __name__ == "__main__":
    unittest.main()
