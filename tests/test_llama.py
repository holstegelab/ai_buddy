import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_buddy import llama


REPLY = {"goal": "Count samples with low depth.", "questions": ["What depth threshold?"]}
SCHEMA = {"type": "object", "required": ["goal", "questions"]}


def record(system="Agent", prompt="Invented task", max_tokens=512):
    return {"system": system, "prompt": prompt, "schema": SCHEMA, "max_tokens": max_tokens}


class ReplyTests(unittest.TestCase):
    def test_only_one_plain_object_is_accepted(self):
        for raw in (b"[]", b"{}", b"\xff", b"{bad", b"[" * 2000, b'{"a":1,"a":2}', b'{"a":NaN}', b'{"b":1e999}',
                    b'{"a":"\\ud800"}', b'{"a": "' + b"x" * 70000 + b'"}'):
            with self.subTest(raw=raw[:40]), self.assertRaises(llama.LlamaError):
                llama._object(raw, llama._MAX_REPLY)

    def test_instructions_are_separate_and_replies_must_be_complete(self):
        llm = Mock()
        llm.tokenize.return_value = [1, 2]
        choice = {"message": {"content": json.dumps(REPLY)}, "finish_reason": "stop"}
        llm.create_chat_completion.return_value = {"choices": [choice]}
        self.assertEqual(llama._complete(llm, record("Agent one"), 4096), REPLY)
        call = llm.create_chat_completion.call_args.kwargs
        self.assertEqual([item["content"] for item in call["messages"]], ["Agent one", "Invented task"])
        self.assertEqual(call["response_format"]["schema"], SCHEMA)
        self.assertNotIn("tools", call)
        choice["finish_reason"] = "length"
        with self.assertRaises(llama.LlamaError):
            llama._complete(llm, record(), 4096)
        llm.tokenize.return_value = [1] * 3072
        with self.assertRaises(llama.LlamaError):
            llama._complete(llm, record(), 4096)
        self.assertEqual(llm.create_chat_completion.call_count, 2)


class SandboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.model = root / "tiny $model.gguf"
        self.model.write_bytes(b"GGUF")
        self.runtime = root / "runtime"
        (self.runtime / "lib").mkdir(parents=True)
        python = self.runtime / "bin/python"
        python.parent.mkdir()
        python.touch(mode=0o700)

    def ask(self, prompt="How many samples?", **settings):
        with llama.llama_session(model=self.model, runtime=self.runtime, **settings) as session:
            return session.agent("Agent", prompt, SCHEMA, 512)

    @patch("ai_buddy.llama.shutil.which", return_value="/usr/bin/bwrap")
    def test_mounts_and_limits(self, which):
        command = llama._command(self.model, self.runtime, 3, 0, 8192)
        mounts = {command[i + 1]: command[i + 2] for i, arg in enumerate(command) if arg == "--ro-bind"}
        self.assertEqual(mounts[str(self.model)], "/model.gguf")
        self.assertEqual(mounts[str(self.runtime / "lib")], "/runtime/lib")
        self.assertEqual(mounts[str(self.runtime / "bin/python")], "/runtime/bin/python")
        self.assertNotIn(str(self.model.parent), mounts)
        self.assertNotIn(str(self.runtime), mounts)
        self.assertIn("--unshare-all", command)
        self.assertIn("--cap-drop", command)
        self.assertNotIn("--bind", command)
        self.assertNotIn("--dev-bind", command)
        self.assertIn("-I", command)
        self.assertEqual(command[-3:], ["3", "0", "8192"])

    @patch("ai_buddy.llama.subprocess.Popen")
    def test_no_fallback_or_invalid_settings(self, popen):
        with patch("ai_buddy.llama.shutil.which", return_value=None):
            with self.assertRaisesRegex(llama.LlamaError, "bubblewrap"):
                self.ask()
        with patch("ai_buddy.llama.shutil.which", return_value="/usr/bin/bwrap"):
            for options in ({"threads": 0}, {"threads": True}, {"timeout": float("nan")}):
                with self.assertRaises(llama.LlamaError):
                    self.ask(**options)
            self.runtime = self.runtime.parent
            with self.assertRaisesRegex(llama.LlamaError, "conda"):
                self.ask()
            self.model = self.model.parent
            with self.assertRaisesRegex(llama.LlamaError, "GGUF"):
                self.ask()
        popen.assert_not_called()

    def test_reject_an_oversized_or_damaged_request_before_the_worker_reads_it(self):
        for prompt in ("x" * 140000, "\ud800"):
            with self.assertRaises(llama.QuestionError):
                self.fake_worker("raise SystemExit(bool(input()))", prompt=prompt)

    def fake_worker(self, code, **settings):
        # Replace the entire sandbox with a tiny, trusted offline JSONL fixture.
        command = [sys.executable, "-I", "-B", "-c", code]
        with patch("ai_buddy.llama._command", return_value=command):
            return self.ask(**settings)

    @patch.dict(os.environ, {"FAKE_SECRET": "not for model", "PYTHONPATH": "/unused"})
    def test_stdin_only_and_no_inherited_environment(self):
        result = self.fake_worker(
            "import json, os, sys\n"
            "assert not {'FAKE_SECRET', 'PYTHONPATH'} & os.environ.keys()\n"
            "assert len(sys.argv) == 1\n"
            "assert json.loads(sys.stdin.readline())['prompt'] == 'How many samples?'\n"
            f"print({json.dumps({'turn': 1, 'offloaded': None, 'answer': REPLY})!r}, flush=True)\n"
            "assert not sys.stdin.read()")
        self.assertEqual(result, REPLY)

    def test_worker_failure_is_bounded_and_private(self):
        for code in ("print('private malformed reply')",
                     "import sys; sys.exit('private diagnostic')",
                     "print('x' * 1000000)",
                     f"print({json.dumps(REPLY)!r}); print()"):
            with self.subTest(code=code[:30]), self.assertRaises(llama.LlamaError) as error:
                self.fake_worker(code)
            self.assertNotIn("private", str(error.exception))
        with patch("ai_buddy.llama._LONGEST", 0), self.assertRaisesRegex(llama.LlamaError, "timed out"):
            self.fake_worker("import time; time.sleep(2)", timeout=0.05)
        with patch("ai_buddy.llama._LONGEST", 0), self.assertRaisesRegex(llama.LlamaError, "timed out"):
            self.fake_worker("import time; time.sleep(2)", prompt="x" * 100000, timeout=0.05)
