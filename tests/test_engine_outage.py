import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools/exo_translate_v4_5.py"
SOURCE = "We can try again tomorrow."
TARGET = "Podemos tentar de novo amanhã."
OLD = "Vamos tentar novamente amanhã.\n".encode()


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class EngineOutageTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "a.exo"
        self.source.write_text(SOURCE + "\n")
        self.output = self.root / "output"
        self.output.mkdir()
        self.dest = self.output / self.source.name
        self.dest.write_bytes(OLD)
        self.cache = self.root / "cache.sqlite3"
        self.reject = self.root / "reject.jsonl"
        spec = importlib.util.spec_from_file_location("exo_outage", SCRIPT)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def response(self, target):
        return io.BytesIO(json.dumps({
            "response": target, "done": True, "done_reason": "stop",
        }).encode())

    def timeout(self, *_args, **_kwargs):
        raise TimeoutError("synthetic timeout")

    def invoke(self, answer, *options):
        argv = [str(SCRIPT), str(self.source), "--apply", "--replace-output",
                "--output", str(self.output), "--cache", str(self.cache),
                "--reject-log", str(self.reject), "--warning-log",
                str(self.root / "warnings.jsonl"), *options]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(self.mod, "time", Clock()), \
             patch.object(self.mod.urllib.request, "urlopen", side_effect=answer) as http, \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                self.mod.main()
            except SystemExit as exc:
                # Running the script directly would print a string SystemExit
                # to stderr and exit nonzero.
                failure = exc.code
            else:
                failure = None
        return failure, http.call_count, stdout.getvalue(), stderr.getvalue()

    def assertOutage(self, result, expected_calls=4):
        failure, calls, stdout, stderr = result
        self.assertEqual(calls, expected_calls)
        self.assertEqual(failure, "All engines failed; cache preserved.")
        self.assertNotIn("publishing partial output", stderr)
        self.assertNotIn("Written:", stdout)
        self.assertEqual(self.source.read_text().splitlines()[0], SOURCE)
        self.assertFalse(self.reject.exists())

    def test_total_outage_preserves_existing_output(self):
        result = self.invoke(self.timeout)
        self.assertEqual(self.dest.read_bytes(), OLD)
        self.assertOutage(result)

    def test_total_outage_strict_is_failure_too(self):
        result = self.invoke(self.timeout, "--strict")
        self.assertEqual(self.dest.read_bytes(), OLD)
        self.assertOutage(result)

    def test_total_outage_does_not_create_output(self):
        self.dest.unlink()
        result = self.invoke(self.timeout)
        self.assertFalse(self.dest.exists())
        self.assertOutage(result)

    def test_completed_cache_rows_survive_and_resume(self):
        second = "Take care of yourself."
        second_target = "Cuide de si."
        self.source.write_text(SOURCE + "\n" + second + "\n")

        def first_only(req, **_kwargs):
            prompt = json.loads(req.data)["prompt"]
            if prompt.endswith(SOURCE):
                return self.response(TARGET)
            self.timeout()

        result = self.invoke(first_only)
        self.assertEqual(self.dest.read_bytes(), OLD)
        with sqlite3.connect(self.cache) as db:
            self.assertEqual(db.execute("SELECT source,target FROM cache_v41").fetchall(),
                             [(SOURCE, TARGET)])
        self.assertOutage(result, 5)

        def remaining(req, **_kwargs):
            self.assertTrue(json.loads(req.data)["prompt"].endswith(second))
            return self.response(second_target)

        failure, calls, _, _ = self.invoke(remaining)
        self.assertIsNone(failure)
        self.assertEqual(calls, 1)
        self.assertEqual(self.dest.read_text(), TARGET + "\n" + second_target + "\n")

    def test_healthy_then_cache_only(self):
        failure, calls, _, _ = self.invoke(lambda *_a, **_k: self.response(TARGET))
        self.assertIsNone(failure)
        self.assertEqual(calls, 1)
        self.assertEqual(self.dest.read_text(), TARGET + "\n")
        failure, calls, _, _ = self.invoke(self.timeout)
        self.assertIsNone(failure)
        self.assertEqual(calls, 0)
        self.assertEqual(self.dest.read_text(), TARGET + "\n")

    def test_content_rejection_keeps_partial_and_strict_contracts(self):
        rejected = lambda *_a, **_k: self.response(SOURCE)
        failure, calls, _, stderr = self.invoke(rejected)
        self.assertIsNone(failure)
        self.assertEqual(calls, 2)
        self.assertIn("publishing partial output", stderr)
        self.assertEqual(self.dest.read_text(), SOURCE + "\n")
        self.dest.write_bytes(OLD)
        failure, calls, _, stderr = self.invoke(rejected, "--strict")
        self.assertIsNone(failure)
        self.assertEqual(calls, 2)
        self.assertIn("output not written (--strict)", stderr)
        self.assertEqual(self.dest.read_bytes(), OLD)

    def test_fallback_provider_can_recover(self):
        with patch.object(self.mod.shutil, "which", return_value="/fake/trans"), \
             patch.object(self.mod.subprocess, "run", return_value=subprocess.CompletedProcess(
                 [], 0, stdout=TARGET + "\n", stderr="")) as trans:
            failure, calls, _, _ = self.invoke(self.timeout, "--engines", "ollama", "google")
        self.assertIsNone(failure)
        self.assertEqual(calls, 4)
        self.assertEqual(trans.call_count, 1)
        self.assertEqual(self.dest.read_text(), TARGET + "\n")


if __name__ == "__main__":
    unittest.main()
