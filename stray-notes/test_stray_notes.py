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

    def dated(self, rel, day, body="notes\n"):
        p = self.note(rel, body)
        t = time.mktime(time.strptime(day + " 12", "%Y-%m-%d %H"))
        os.utime(p, (t, t))
        return p

    def daily(self, day, events):
        block = "\n".join("- 10:00 %s" % e for e in events) or "_Nothing in the calendar._"
        self.note("Daily/%s.md" % day, "# %s\n\n<!--cal-start-->\n%s\n<!--cal-end-->\n" % (day, block))

    def placed(self, data=None):
        props, other, secret = sn.scan(self.v)
        sn.place_unplaced(self.v, props, other, data)
        return {p["file"][:-3]: p for p in props}, {p["file"][:-3]: p for p in other}

    def test_same_day_single_event_proposes_event_folder(self):
        self.daily("2026-10-09", ["RE: Open data roundtable"])
        self.dated("Notes from the room.md", "2026-10-09", "the open data panel said...\n")
        self.dated("key takeaways.md", "2026-10-09", "1. Roundtable agreed on standards\n")
        self.dated("unrelated jottings.md", "2026-10-09", "buy stamps\n")   # does not mention the event
        self.dated("Concept notes.md", "2026-10-09")                 # routed by a rule: keeps its rule
        self.dated("stray thought.md", "2026-10-10")
        by, other = self.placed()
        for t in ("Notes from the room", "key takeaways"):
            self.assertEqual(by[t]["target"], "Resources/Meeting Notes/2026-10-09 Open data roundtable/%s" % t)
            self.assertIn("calendar that day: RE: Open data roundtable", by[t]["note"])
        self.assertEqual(by["Concept notes"]["target"], "Projects/Project Ideas/Concept notes")
        self.assertIn("stray thought", other)
        self.assertIn("calendar: RE: Open data roundtable", other["unrelated jottings"]["hint"])

    def test_single_event_not_mentioned_only_hints(self):
        # calendar-people appends the person's link; the notes are about something else that day
        self.daily("2026-10-09", ["Sam - Owner — [[Resources/People/Sam Okafor|Sam Okafor]]"])
        self.dated("Panel one.md", "2026-10-09", "standards and procurement\n")
        self.dated("recap jottings.md", "2026-10-09", "procurement is where policy becomes practice\n")
        os.environ["SELF_NAMES"] = "Owner"
        try:
            by, other = self.placed()
        finally:
            del os.environ["SELF_NAMES"]
        self.assertEqual(by, {})
        self.assertEqual(other["Panel one"]["hint"], "same day as [[recap jottings]]; calendar: Sam - Owner")

    def test_same_day_without_single_event_only_hints(self):
        self.daily("2026-10-09", ["Workshop", "Dinner with team"])
        self.dated("Notes from the room.md", "2026-10-09")
        self.dated("key takeaways.md", "2026-10-09")
        self.dated("Quiet day A.md", "2026-10-11")
        self.dated("Quiet day B.md", "2026-10-11")                    # no daily note at all
        by, other = self.placed()
        self.assertEqual(by, {})
        self.assertEqual(other["Notes from the room"]["hint"], "same day as [[key takeaways]]; calendar: Workshop; Dinner with team")
        self.assertEqual(other["Quiet day A"]["hint"], "same day as [[Quiet day B]]")
        text = sn.render_review(*sn.scan(self.v))                     # render without the pass still works
        self.assertIn("[[key takeaways]]", text)

    def test_bulk_same_day_is_ignored(self):
        self.daily("2026-10-09", ["Open data roundtable"])
        for i in range(sn.SAME_DAY_MAX + 1):
            self.dated("open data scrap %d.md" % i, "2026-10-09")
        by, other = self.placed()
        self.assertEqual(by, {})
        self.assertFalse(any(p.get("hint") for p in other.values()))

    def suggestions(self, data, entries, generated=None):
        import json
        os.makedirs(data, exist_ok=True)
        json.dump({"generated": generated or time.strftime("%Y-%m-%dT%H:%M:%S"), "suggestions": entries},
                  open(os.path.join(data, sn.SUGGESTIONS_FILE), "w"))

    def entry(self, rel, folder, **kw):
        e = {"folder": folder, "best": 0.71, "share": 0.8, "votes": 3, "voters": 4,
             "neighbours": [["Projects/Orbit/Plan.md", 0.71], ["Projects/Orbit/Budget.md", 0.66]],
             "mtime": int(os.stat(os.path.join(self.v, rel)).st_mtime)}
        e.update(kw)
        return e

    def test_similar_notes_suggestion_becomes_move(self):
        self.note("musings on standards.md")
        self.note("Changed since.md")
        data = os.path.join(self.v, ".data")
        self.suggestions(data, {"musings on standards.md": self.entry("musings on standards.md", "Projects/Orbit"),
                                "Changed since.md": self.entry("Changed since.md", "Projects/Orbit", mtime=1),
                                "Gone.md": {"folder": "Projects/Orbit", "mtime": 1}})
        by, other = self.placed(data)
        self.assertEqual(by["musings on standards"]["target"], "Projects/Orbit/musings on standards")
        self.assertEqual(by["musings on standards"]["note"], "similar notes are filed here: best match 0.71, 3 of 4 votes: "
                                                "[[Projects/Orbit/Plan]], [[Projects/Orbit/Budget]]")
        self.assertIn("Changed since", other)                         # edited after the vote: suggestion dropped
        line = [l for l in sn.render_review(list(by.values()), [], []).split("\n") if "musings on standards" in l][0]
        self.assertTrue(line.startswith("- [ ] **move** [[musings on standards]] → `Projects/Orbit/musings on standards` ("))

    def test_stale_or_broken_suggestions_ignored(self):
        self.note("musings on standards.md")
        data = os.path.join(self.v, ".data")
        self.suggestions(data, {"musings on standards.md": self.entry("musings on standards.md", "Projects/Orbit")}, generated="2026-01-01T00:00:00")
        self.assertIn("musings on standards", self.placed(data)[1])
        open(os.path.join(data, sn.SUGGESTIONS_FILE), "w").write("{not json")
        self.assertIn("musings on standards", self.placed(data)[1])

    def test_ticked_suggestion_moves_note(self):
        self.note("musings on standards.md", "thoughts\n")
        data = os.path.join(self.v, ".data")
        self.suggestions(data, {"musings on standards.md": self.entry("musings on standards.md", "Projects/Orbit")})
        props, other, secret = sn.scan(self.v)
        sn.place_unplaced(self.v, props, other, data)
        rp = os.path.join(self.v, sn.REVIEW_REL)
        os.makedirs(os.path.dirname(rp))
        open(rp, "w").write(sn.render_review(props, other, secret).replace("- [ ]", "- [x]"))
        self.assertEqual(sn.apply_ticked(self.v), ["moved musings on standards.md -> Projects/Orbit/musings on standards.md"])

    def test_merge_keeps_edited_move_line(self):
        self.note("Concept notes.md")
        new = sn.render_review(*sn.scan(self.v))
        old = new.replace("`Projects/Project Ideas/Concept notes`", "`Projects/Orbit/Concept notes`")
        self.assertIn("`Projects/Orbit/Concept notes`", sn.merge_review(old, new))


if __name__ == "__main__":
    unittest.main()
