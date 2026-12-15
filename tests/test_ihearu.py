import ast
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import make_synthetic_child  # noqa: E402
import mock_agent  # noqa: E402
from ihearu import phonology as P  # noqa: E402
from ihearu.evalsuite import evaluate  # noqa: E402
from ihearu.service import Project, respell  # noqa: E402


def tree_hash(root):
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode() + p.read_bytes())
    return h.hexdigest()


class TestPhonology(unittest.TestCase):
    def test_parse_render_roundtrip(self):
        for ipa in ("b ə . ˈn æ . n ə", "ˈm ɪ l k", "ˈs t r ɔ . b ɛ . r i"):
            self.assertEqual(P.render(P.parse(ipa)), ipa)

    def test_patterns(self):
        cases = {("WSD", "b ə . ˈn æ . n ə"): "nænə", ("CR", "ˈs p u n"): "pun", ("FRONT", "ˈk ʌ p"): "tʌp",
                 ("FCD", "ˈd ɔ g"): "dɔ", ("STOP", "ˈs ʌ n"): "tʌn", ("GLIDE", "ˈr e n"): "wen", ("REDUP", "ˈb ɑ . t ə l"): "bɑbɑ",
                 ("CR", "ˈm ɪ l k"): "mɪk"}
        for (proc, ipa), want in cases.items():
            self.assertEqual(P.pretty(P.apply_process(proc, P.parse(ipa))), want, proc)

    def test_distance(self):
        self.assertEqual(P.distance("d ʌ k", "d ʌ k"), 0)
        self.assertAlmostEqual(P.distance("t ʌ", "d ʌ k"), P.distance("d ʌ k", "t ʌ"))
        self.assertLess(P.distance("t ʌ", "d ʌ"), P.distance("t ʌ", "m i"))

    def test_respell(self):
        self.assertEqual(respell("ˈb ɑ . b ɑ"), "bahbah")

    def test_recogniser_symbols_map_to_ihearu_sounds(self):
        from ihearu.audio import to_inventory   # pure Python; no PyTorch needed for the mapping
        heard = "ð ə d ɑː ɡ w ʌ n t s m ɔːɹ dʒ uː s ɾ ɐ ʔ oʊ"
        self.assertEqual(" ".join(p for t in heard.split() for p in to_inventory(t)),
                         "ð ə d ɑ g w ʌ n t s m ɔ r dʒ u s t ə o")


class TestAudioOptional(unittest.TestCase):
    def test_audio_module_imports_without_pytorch(self):
        import importlib
        mod = importlib.import_module("ihearu.audio")
        self.assertTrue(hasattr(mod, "Recogniser"))     # heavy imports happen only when a Recogniser is created


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ih_test_"))
        make_synthetic_child.main([str(self.tmp / "demo")])
        self.fam = self.tmp / "demo" / "family"
        self.key = self.tmp / "demo" / "answer_key.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSyntheticChild(Base):
    def test_deterministic_and_key_kept_apart(self):
        make_synthetic_child.main([str(self.tmp / "again")])
        self.assertEqual(tree_hash(self.fam), tree_hash(self.tmp / "again" / "family"))
        self.assertFalse((self.fam / "answer_key.json").exists())
        moments = [json.loads(l) for l in (self.fam / "moments.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all("meaning" not in m for m in moments))
        key = json.loads(self.key.read_text(encoding="utf-8"))
        self.assertEqual(len(key["moments"]), len(moments))
        self.assertIn("babble", {v["kind"] for v in key["moments"].values()})


class TestPipeline(Base):
    def test_import_pending_and_validation(self):
        before = tree_hash(self.fam)
        proj = Project(str(self.tmp / "state"))
        res = proj.import_family(str(self.fam))
        self.assertEqual(res["glossary_entries_added"], 20)
        m = proj.pending(2)["moments"][0]
        self.assertTrue(m["candidates"])
        self.assertIn("sounds_like", m["child_said"])
        mid = m["moment_id"]
        bad = [
            [{"meaning": "milk", "confidence": 1.4}],
            [{"meaning": "milk", "confidence": 0.2}, {"meaning": "juice", "confidence": 0.5}],
            [{"meaning": "milk", "confidence": 0.7}, {"meaning": "juice", "confidence": 0.6}],
            [],
        ]
        for s in bad:
            self.assertFalse(proj.suggest(mid, s)["accepted"], s)
        ok = proj.suggest(mid, [{"meaning": "the Milk!", "confidence": 0.6, "reason": "x"}])
        self.assertTrue(ok["accepted"])
        row = json.loads(proj.q1("SELECT ranked FROM suggestions WHERE moment_id=?", mid)["ranked"])
        self.assertEqual(row[0]["meaning"], "milk")
        with self.assertRaises(ValueError):
            proj.suggest(mid, [{"meaning": "milk", "confidence": 0.5}])
        self.assertEqual(tree_hash(self.fam), before)

    def test_simulated_parent_confirms_only_after_a_day_and_glossary_grows(self):
        proj = Project(str(self.tmp / "state"), str(self.key))
        proj.import_family(str(self.fam))
        first = proj.pending(8)["moments"]
        self.assertEqual({m["day"] for m in first}, {1})
        for m in first[:-1]:
            proj.suggest(m["moment_id"], [], abstain=True, reason="test")
        self.assertEqual(proj.q1("SELECT count(*) n FROM glossary")["n"], 20)
        mock_agent.run(proj, verbose=False)
        self.assertGreater(proj.q1("SELECT count(*) n FROM glossary")["n"], 100)
        self.assertEqual(proj.q1("SELECT count(*) n FROM moments WHERE status='new'")["n"], 0)
        by = {r["confirmed_by"] for r in proj.q("SELECT confirmed_by FROM glossary")}
        self.assertEqual(by, {"parent", "simulated parent (answer key)"})
        ev = evaluate(proj, json.loads(self.key.read_text(encoding="utf-8")))
        self.assertEqual(ev["moments_scored"], 126)
        self.assertIsNotNone(ev["code_only_baseline_first"])
        self.assertGreater(ev["right_meaning_first"], ev["code_only_baseline_first"])   # context beats sound alone
        self.assertTrue(Path(proj.dir / "caregiver_card.html").exists())

    def test_person_confirmation_and_guards(self):
        proj = Project(str(self.tmp / "state"))
        proj.import_family(str(self.fam))
        mid = proj.pending(1)["moments"][0]["moment_id"]
        proj.confirm(mid, "Cookie", by="child")
        g = proj.q1("SELECT * FROM glossary WHERE moment_id=?", mid)
        self.assertEqual((g["meaning"], g["confirmed_by"]), ("cookie", "child"))
        with self.assertRaises(ValueError):
            proj.confirm(mid, "cookie", by="model")
        self.assertFalse(proj.save_notes("Kit has a severe delay", [])["accepted"])
        self.assertFalse(proj.save_notes("ok", [{"pattern": "MADE_UP"}])["accepted"])
        self.assertTrue(proj.save_notes("Kit often leaves off the last sound.", [{"pattern": "FCD"}])["accepted"])
        self.assertFalse(proj.write_card("Kit has a speech disorder.", [])["accepted"])
        res = proj.write_card("Kit loves trucks and talks a lot.", ["Offer two choices."])
        html = Path(res["card"]).read_text(encoding="utf-8")
        self.assertIn("cookie", html)
        self.assertIn("leaves off the last sound", html)
        proj.forget_everything()
        self.assertFalse(any(Path(self.tmp / "state").iterdir()))


class TestMcpAndPackaging(Base):
    def test_stdio_round_trip_and_no_confirm_tool(self):
        p = subprocess.Popen([sys.executable, "-m", "ihearu", "--state", str(self.tmp / "ms"), "mcp"], cwd=str(ROOT),
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

        def call(i, method, params=None):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
            p.stdin.flush()
            return json.loads(p.stdout.readline())["result"]

        try:
            self.assertEqual(call(1, "initialize")["serverInfo"]["name"], "ihearu")
            names = {t["name"] for t in call(2, "tools/list")["tools"]}
            self.assertFalse(any("confirm" in n for n in names))
            self.assertIn("ih_suggest", names)
            imp = json.loads(call(3, "tools/call", {"name": "ih_import", "arguments": {"folder": str(self.fam)}})["content"][0]["text"])
            self.assertEqual(imp["glossary_entries_added"], 20)
            pend = json.loads(call(4, "tools/call", {"name": "ih_pending", "arguments": {"n": 2}})["content"][0]["text"])
            self.assertEqual(len(pend["moments"]), 2)
        finally:
            p.stdin.close()
            p.wait(timeout=10)

    def test_plugin_valid_and_no_networking_code(self):
        import build_plugin
        errors, info = build_plugin.check()
        self.assertEqual(errors, [])
        self.assertEqual(info["skills"], ["ihearu"])
        banned = {"socket", "ssl", "http", "urllib", "requests", "httpx", "ftplib", "smtplib", "asyncio", "websocket"}
        for f in (ROOT / "ihearu").glob("*.py"):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
                for m in mods:
                    self.assertNotIn(m.split(".")[0], banned, f"{f.name} imports {m}")
        tmp = self.tmp / "zips"
        e1, i1 = build_plugin.build(dest=tmp / "a.zip")
        e2, i2 = build_plugin.build(dest=tmp / "b.zip")
        self.assertEqual(i1["sha256"], i2["sha256"])
        self.assertIn("skills/ihearu/SKILL.md", zipfile.ZipFile(tmp / "a.zip").namelist())


if __name__ == "__main__":
    unittest.main()
