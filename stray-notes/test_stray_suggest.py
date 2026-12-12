import json, math, os, shutil, sys, tempfile, time, types, unittest
import stray_notes as sn
import stray_suggest as ss

OLD = time.time() - 2 * 86400


class Vote(unittest.TestCase):
    def test_folder_of(self):
        self.assertEqual(ss.folder_of("Projects/Writing/Previous versions/Draft 2.md"), "Projects/Writing")
        self.assertEqual(ss.folder_of("Resources/Meeting Notes/Some event/Part 1.md"), "Resources/Meeting Notes")
        self.assertEqual(ss.folder_of("Projects/HAR/HAR 2026/Deep/x.md"), "Projects/HAR/HAR 2026")
        self.assertEqual(ss.folder_of("Projects/Plan.md"), "Projects")

    def test_clear_winner(self):
        v = ss.vote([("Projects/Orbit/a.md", 0.8), ("Projects/Orbit/b.md", 0.7), ("Projects/Writing/c.md", 0.62),
                     ("Projects/Orbit/d.md", 0.55)])                               # below the floor: no vote
        self.assertEqual((v["folder"], v["votes"], v["voters"], v["best"]), ("Projects/Orbit", 2, 3, 0.8))
        self.assertEqual(v["neighbours"], [("Projects/Orbit/a.md", 0.8), ("Projects/Orbit/b.md", 0.7)])

    def test_no_clear_winner(self):
        self.assertIsNone(ss.vote([("Projects/Orbit/a.md", 0.7), ("Projects/Writing/b.md", 0.7)]))     # split vote
        self.assertIsNone(ss.vote([("Projects/Orbit/a.md", 0.9)]))                                     # one voice
        self.assertIsNone(ss.vote([("Projects/Orbit/a.md", 0.5), ("Projects/Orbit/b.md", 0.5)]))       # all weak
        self.assertIsNone(ss.vote([("Projects/a.md", 0.9), ("Projects/b.md", 0.9)]))                   # too broad


class FakeQdrant:
    """Just enough of qdrant_client for stray_suggest: chunks are (path, vector)."""
    chunks = []

    def __init__(self, **kw):
        pass

    @staticmethod
    def _path(flt, key):
        return getattr(flt, key)[0].match.value

    def scroll(self, coll, limit, offset, with_vectors, with_payload, scroll_filter):
        want = self._path(scroll_filter, "must")
        return [types.SimpleNamespace(vector=v) for p, v in self.chunks if p == want], None

    def query_points(self, coll, query, limit, with_payload, query_filter):
        skip = self._path(query_filter, "must_not")
        cos = lambda a, b: sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))
        pts = [types.SimpleNamespace(score=cos(query, v), payload={"path": p}) for p, v in self.chunks if p != skip]
        return types.SimpleNamespace(points=sorted(pts, key=lambda r: -r.score)[:limit])


def install_fake():
    ns = lambda **kw: types.SimpleNamespace(**kw)
    models = types.ModuleType("qdrant_client.models")
    models.Filter, models.FieldCondition, models.MatchValue = ns, ns, ns
    mod = types.ModuleType("qdrant_client")
    mod.QdrantClient, mod.models = FakeQdrant, models
    sys.modules["qdrant_client"], sys.modules["qdrant_client.models"] = mod, models


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.v, self.d = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.makedirs(os.path.join(self.v, "Resources/People"))
        for rel in ("orbit thoughts.md", "odd one out.md"):
            open(os.path.join(self.v, rel), "w").write("text\n")
            os.utime(os.path.join(self.v, rel), (OLD, OLD))
        os.utime(os.path.join(self.v, "odd one out.md"), (OLD - 3 * 86400,) * 2)    # different day: no same-day group
        FakeQdrant.chunks = [
            ("orbit thoughts.md", [1.0, 0.1, 0.0]),
            ("odd one out.md", [0.0, 0.0, 1.0]),
            ("Projects/Orbit/Plan.md", [0.95, 0.2, 0.0]),
            ("Projects/Orbit/Budget.md", [0.9, 0.3, 0.05]),
            ("Projects/Writing/Essay.md", [0.3, 0.9, 0.0]),
            ("Resources/LinkedIn Posts/Reading List/Post.md", [1.0, 0.1, 0.0]),     # a capture: never votes
        ]
        install_fake()

    def tearDown(self):
        shutil.rmtree(self.v); shutil.rmtree(self.d)
        for k in ("qdrant_client", "qdrant_client.models"):
            sys.modules.pop(k, None)

    def run_main(self, *extra):
        argv = sys.argv
        sys.argv = ["stray_suggest.py", "--vault", self.v, "--data", self.d] + list(extra)
        try:
            return ss.main()
        finally:
            sys.argv = argv

    def test_writes_suggestions_that_stray_notes_uses(self):
        self.assertEqual(self.run_main(), 0)
        d = json.load(open(os.path.join(self.d, sn.SUGGESTIONS_FILE)))
        self.assertEqual(set(d["suggestions"]), {"orbit thoughts.md"})
        self.assertEqual(d["suggestions"]["orbit thoughts.md"]["folder"], "Projects/Orbit")
        props, other, secret = sn.scan(self.v)
        sn.place_unplaced(self.v, props, other, self.d)
        self.assertEqual([p["target"] for p in props], ["Projects/Orbit/orbit thoughts"])
        self.assertEqual([p["rel"] for p in other], ["odd one out.md"])

    def test_dry_run_writes_nothing(self):
        self.run_main("--dry-run")
        self.assertFalse(os.path.exists(os.path.join(self.d, sn.SUGGESTIONS_FILE)))


if __name__ == "__main__":
    unittest.main()
