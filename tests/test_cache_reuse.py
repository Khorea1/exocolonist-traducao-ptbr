"""Exercise the CLI with a synthetic story and no model/network calls."""
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "exo_translate_v4_5.py"
POLICY = json.dumps(["v4.6", ["ollama"], "translategemma:12b", "http://127.0.0.1:11434"])


class CacheReuseTest(unittest.TestCase):
    def run_translation(self, root, out, *, source=None, output_name="sample.exo", again="De novo!"):
        spec = importlib.util.spec_from_file_location("translator", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        calls = []
        replies = {
            "We will try ZXM0000XZ today.": "Vamos tentar ZXM0000XZ hoje.",
            "Again": again,
            "Later": "Mais tarde",
            "We will _try_ again today.": "Vamos tentar novamente hoje.",
        }

        def fake_urlopen(req, timeout):
            payload = json.loads(req.data)
            source = payload["prompt"].removeprefix(mod.PROMPT)
            calls.append((source, payload["options"]["seed"]))
            return io.BytesIO(json.dumps(dict(
                done=True, done_reason="stop", response=replies[source]
            )).encode())

        argv = [str(SCRIPT), str(source or root / "sample.exo"), "--apply", "--strict",
                "--output", str(root / out), "--cache", str(root / "cache.db"),
                "--reject-log", str(root / "reject.jsonl"),
                "--warning-log", str(root / "warning.jsonl")]
        with patch.object(sys, "argv", argv), patch.object(
            mod.urllib.request, "urlopen", fake_urlopen
        ), patch.object(mod.subprocess, "run", side_effect=AssertionError("Unexpected external process")):
            mod.main()
        return calls, (root / out / output_name).read_bytes()

    def test_skipped_file_does_not_classify_later_plain_text_as_branch(self):
        # The same cache row must be usable whether a plain file is rebuilt
        # alone or after an earlier file whose output already exists.
        for whole_directory in (False, True):
            with self.subTest(whole_directory=whole_directory), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "a.exo").write_text("We will try [Again|Later] today.\n", encoding="utf-8")
                (root / "b.exo").write_text("Again\n", encoding="utf-8")
                (root / "out").mkdir()
                sentinel = root / "out" / "a.exo"
                sentinel.write_bytes(b"existing output\n")
                with sqlite3.connect(root / "cache.db") as db:
                    db.execute("CREATE TABLE cache_v41 (policy TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, engine TEXT NOT NULL, PRIMARY KEY(policy, source))")
                    db.execute("INSERT INTO cache_v41 VALUES (?,?,?,?)",
                               (POLICY, "Again", "De novo!", "translategemma:12b"))
                calls, output = self.run_translation(
                    root, "out", source=root if whole_directory else root / "b.exo",
                    output_name="b.exo", again="De novo")
                self.assertEqual(sentinel.read_bytes(), b"existing output\n")
                self.assertEqual((calls, output), ([], "De novo!\n".encode()))

    def test_retry_accepted_branch_is_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.exo").write_text("We will try [Again|Later] today.\n", encoding="utf-8")
            first_calls, first = self.run_translation(root, "first")
            self.assertEqual(first, "Vamos tentar [De novo!|Mais tarde] hoje.\n".encode())
            self.assertCountEqual(first_calls, [
                ("We will try ZXM0000XZ today.", 42), ("Again", 42),
                ("Again", 43), ("Later", 42)])
            second_calls, second = self.run_translation(root, "second")
            self.assertEqual(second, first)
            self.assertEqual(second_calls, [])

    def test_emphasis_fallback_is_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.exo").write_text("We will _try_ again today.\n", encoding="utf-8")
            first_calls, first = self.run_translation(root, "first")
            self.assertEqual(first, "Vamos tentar novamente hoje.\n".encode())
            self.assertCountEqual(first_calls, [
                ("We will _try_ again today.", 42), ("We will _try_ again today.", 43)])
            second_calls, second = self.run_translation(root, "second")
            self.assertEqual(second, first)
            self.assertEqual(second_calls, [])

    def test_clean_candidate_still_wins_over_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.exo").write_text("We will try [Again|Later] today.\n", encoding="utf-8")
            self.run_translation(root, "first")
            with sqlite3.connect(root / "cache.db") as db:
                old_policy = POLICY.replace("v4.6", "v4.5")
                db.execute("INSERT INTO cache_v41 VALUES (?,?,?,?)",
                           (old_policy, "Again", "De novo", "translategemma:12b"))
            calls, output = self.run_translation(root, "second")
            self.assertEqual(calls, [])
            self.assertEqual(output, "Vamos tentar [De novo|Mais tarde] hoje.\n".encode())

    def test_changed_cache_target_does_not_inherit_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.exo").write_text("We will try [Again|Later] today.\n", encoding="utf-8")
            _, first = self.run_translation(root, "first")
            # An older writer can replace the main row without touching metadata.
            with sqlite3.connect(root / "cache.db") as db:
                db.execute("UPDATE cache_v41 SET target=? WHERE source=?", ("Incorreto!", "Again"))
            calls, second = self.run_translation(root, "second")
            self.assertCountEqual(calls, [("Again", 42), ("Again", 43)])
            self.assertEqual(second, first)

    def test_unmarked_legacy_style_failure_must_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.exo").write_text("We will try [Again|Later] today.\n", encoding="utf-8")
            with sqlite3.connect(root / "cache.db") as db:
                db.execute("CREATE TABLE cache_v41 (policy TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, engine TEXT NOT NULL, PRIMARY KEY(policy, source))")
                db.executemany("INSERT INTO cache_v41 VALUES (?,?,?,?)", [
                    (POLICY, "Again", "Incorreto!", "translategemma:12b"),
                    (POLICY, "Later", "Mais tarde", "translategemma:12b"),
                    (POLICY, "We will try [Again|Later] today.", "Vamos tentar [Again|Later] hoje.", "translategemma:12b"),
                ])
            calls, output = self.run_translation(root, "first")
            self.assertCountEqual(calls, [("Again", 42), ("Again", 43)])
            self.assertEqual(output, "Vamos tentar [De novo!|Mais tarde] hoje.\n".encode())


if __name__ == "__main__":
    unittest.main()
