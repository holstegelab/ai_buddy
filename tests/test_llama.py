import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_buddy import llama


REPLY = {
    "goal": "Count samples with low depth.",
    "inputs": ["VCF"],
    "unit": "one site",
    "output": "percentage of samples",
    "questions": ["What depth threshold?", "How should missing depths count?"],
}


class ReplyTests(unittest.TestCase):
    def test_require_exact_short_fields(self):
        incomplete = REPLY.copy()
        del incomplete["unit"]
        invalid = [incomplete, [], {}, None, {**REPLY, "command": "ignored"}]
        for key in REPLY:
            for value in (None, 42, " ", [" "], ["a"] * 9, ["x" * 401]):
                invalid.append({**REPLY, key: value})
        invalid.extend([{**REPLY, "goal": "a\x1bb"}, {**REPLY, "inputs": []},
                        {**REPLY, "questions": ["a\nb"]}, {**REPLY, "unit": "\ud800"}])
        for raw in [json.dumps(item).encode() for item in invalid] + [
                b"\xff", b"{bad", b"[" * 2000, b'{"goal":"extra",' + json.dumps(REPLY).encode()[1:]]:
            with self.subTest(raw=raw[:80]), self.assertRaises(llama.LlamaError):
                llama._parse(raw)

    def test_model_completion(self):
        llm = Mock()
        llm.tokenize.return_value = [1, 2]
        choice = {"message": {"content": json.dumps({**REPLY, "questions": []})}, "finish_reason": "stop"}
        llm.create_chat_completion.return_value = {"choices": [choice]}
        self.assertEqual(llama._infer(llm, "{}").questions, ())
        choice["finish_reason"] = "length"
        with self.assertRaises(llama.LlamaError):
            llama._infer(llm, "{}")
        llm.tokenize.return_value = [1] * 3072
        with self.assertRaises(llama.LlamaError):
            llama._infer(llm, "{}")
        self.assertEqual(llm.create_chat_completion.call_count, 2)

    def test_agent_instructions_are_separate_and_replies_must_be_complete(self):
        llm = Mock()
        llm.tokenize.return_value = [1] * 4000
        choice = {"message": {"content": '{"finding":"check the denominator"}'}, "finish_reason": "stop"}
        llm.create_chat_completion.return_value = {"choices": [choice]}
        instructions = []
        for role in ("review", "documentation"):
            result = llama._infer(llm, "Invented task", role)
            self.assertEqual(result, {"finding": "check the denominator"})
            call = llm.create_chat_completion.call_args.kwargs
            self.assertNotIn("tools", call)
            instructions.append(call["messages"][0]["content"])
        self.assertNotEqual(*instructions)
        choice["finish_reason"] = "length"
        with self.assertRaises(llama.LlamaError):
            llama._infer(llm, "Invented task", "documentation")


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

    def ask(self, question="How many samples?", **settings):
        return llama.clarify(question, model=self.model, runtime=self.runtime, **settings)

    @patch("ai_buddy.llama.shutil.which", return_value="/usr/bin/bwrap")
    def test_mounts_and_limits(self, which):
        command = llama._command(self.model, self.runtime, 3)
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
        self.assertEqual(command[-1], "3")

    @patch("ai_buddy.llama.subprocess.Popen")
    def test_no_fallback_or_invalid_settings(self, popen):
        with patch("ai_buddy.llama.shutil.which", return_value=None):
            with self.assertRaisesRegex(llama.LlamaError, "bubblewrap"):
                self.ask()
        with patch("ai_buddy.llama.shutil.which", return_value="/usr/bin/bwrap"):
            for question in ("  ", "x" * 4001, "é" * 3000):
                with self.assertRaises(llama.LlamaError):
                    self.ask(question)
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
            "assert json.loads(sys.stdin.readline()) == {'question': 'How many samples?'}\n"
            "assert not sys.stdin.read()\n"
            f"print({json.dumps(REPLY)!r})")
        self.assertEqual(result, llama.Clarification(
            REPLY["goal"], ("VCF",), "one site", REPLY["output"], tuple(REPLY["questions"])))

    def test_worker_failure_is_bounded_and_private(self):
        for code in ("print('private malformed reply')",
                     "import sys; sys.exit('private diagnostic')",
                     "print('x' * 1000000)",
                     f"print({json.dumps(REPLY)!r}); print()"):
            with self.subTest(code=code[:30]), self.assertRaises(llama.LlamaError) as error:
                self.fake_worker(code)
            self.assertNotIn("private", str(error.exception))
        with self.assertRaisesRegex(llama.LlamaError, "timed out"):
            self.fake_worker("import time; time.sleep(2)", timeout=0.05)

    def test_agent_session_is_fresh_and_payload_is_bounded(self):
        prompt = "Synthetic excerpt " * 1050
        code = ("import json, os, sys\n"
                "assert len(sys.argv) == 1 and 'ANTHROPIC_API_KEY' not in os.environ\n"
                "record = json.loads(sys.stdin.readline())\n"
                "assert not sys.stdin.read() and len(record['prompt']) > 16384\n"
                "print(json.dumps({'role': record['role']}))")
        command = [sys.executable, "-I", "-B", "-c", code]
        options = {"model": self.model, "runtime": self.runtime}
        with patch("ai_buddy.llama._command", return_value=command) as worker:
            for role in ("review", "documentation"):
                result = llama.agent_reply(role, prompt, **options)
                self.assertEqual(result, {"role": role})
            for role, value in (("other", "x"), ("review", ""), ("documentation", "é" * 13000)):
                with self.assertRaises(llama.LlamaError):
                    llama.agent_reply(role, value, **options)
            self.assertEqual(worker.call_count, 2)

    def test_agent_malformed_output_and_blocked_stdin(self):
        with patch("ai_buddy.llama._command", return_value=["fake"]), patch("ai_buddy.llama._exchange") as run:
            for bad in (b"[]", b"{}", b'{"a":1,"a":2}', b'{"a":NaN}', b'{"b":1e999}',
                        b'{"a":"\\ud800"}', b'{"a": "x"}' * 2000):
                run.return_value = bad
                with self.assertRaises(llama.LlamaError):
                    llama.agent_reply("review", "Synthetic", model=self.model, runtime=self.runtime)
        command = [sys.executable, "-I", "-B", "-c", "import time; time.sleep(2)"]
        with patch("ai_buddy.llama._command", return_value=command):
            with self.assertRaisesRegex(llama.LlamaError, "timed out"):
                llama.agent_reply("documentation", "x" * 24000, model=self.model,
                                  runtime=self.runtime, timeout=0.05)
