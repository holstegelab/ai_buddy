"""Optional Linux check of the actual worker and mounts, without a model."""

import os
from pathlib import Path
import shutil
import sys
import sysconfig
import tempfile
import unittest
from unittest.mock import patch

from ai_buddy.llama import LlamaError, agent_reply, clarification_session, clarify


# Only the model API is replaced. Let the production worker validate its
# read-only mounts and exercise JSON, role selection and process boundaries.
STUB = '''
import json
import os
from pathlib import Path
import sys

def llama_supports_gpu_offload():
    return True

class Llama:
    def __init__(self, *, model_path, n_gpu_layers, n_threads, **kwargs):
        assert Path(model_path).read_bytes() == b"invented placeholder"
        assert n_threads == kwargs["n_threads_batch"] == 1
        assert n_gpu_layers in (0, -1) and kwargs["verbose"] == bool(n_gpu_layers)
        if n_gpu_layers:
            print("load_tensors: offloaded 33/33 layers to GPU", file=sys.stderr)
        assert "AI_BUDDY_TEST_MARKER" not in os.environ
        assert not Path("/runtime/private").exists()
        assert Path.cwd() == Path("/tmp")
        Path("/tmp/one-session").touch(exist_ok=False)
        self.turn = 0
        self.ready = True

    def reset(self):
        self.ready = True

    def tokenize(self, content):
        return [1]

    def create_chat_completion(self, *, messages, **options):
        system, question = (entry["content"] for entry in messages)
        assert self.ready
        self.ready = False
        self.turn += 1
        assert options["response_format"]["type"] == "json_object"
        if system.startswith("Independently review"):
            result = {"role": "review", "length": len(question)}
        elif system.startswith("Explain usage"):
            result = {"role": "documentation", "length": len(question)}
        else:
            assert "goal" in options["response_format"]["schema"]["required"]
            if self.turn == 2:
                assert "Previous confirmed topic, only if relevant: low depth" in question
            else:
                assert "Previous confirmed topic" not in question
            result = {"goal": f"Count samples {self.turn}", "inputs": ["VCF"],
                      "unit": "one row per record", "output": "TSV", "questions": []}
        finish = "length" if question == "truncated" else "stop"
        return {"choices": [{"finish_reason": finish, "message": {"content": json.dumps(result)}}]}
'''


class IsolatedWorker(unittest.TestCase):
    def test_three_separate_sessions_and_truncated_reply(self):
        python = Path(sys.executable).resolve()
        stdlib = Path(sysconfig.get_path("stdlib")).resolve()
        if python.parent != Path("/usr/bin") or stdlib.parent != Path("/usr/lib"):
            self.skipTest("Use the Linux system /usr/bin/python3 with its standard library in /usr/lib.")
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            lib = runtime / "lib" / stdlib.name
            lib.mkdir(parents=True)
            (runtime / "bin").mkdir()
            (runtime / "private").write_text("outside the worker", encoding="ascii")
            shutil.copyfile(python, runtime / "bin/python")
            (runtime / "bin/python").chmod(0o700)
            # The worker already exposes /usr/lib read-only. Link only the
            # standard library, never the user's site packages or home.
            for path in stdlib.iterdir():
                if path.name not in ("site-packages", "dist-packages", "__pycache__", "llama_cpp.py"):
                    (lib / path.name).symlink_to(path)
            (lib / "llama_cpp.py").write_text(STUB, encoding="utf-8")
            model = Path(tmp) / "invented.gguf"
            model.write_bytes(b"invented placeholder")
            options = dict(model=model, runtime=runtime, threads=1, timeout=15)
            with patch.dict(os.environ, {"AI_BUDDY_TEST_MARKER": "invented"}):
                result = clarify("How many samples per record?", **options)
                self.assertEqual(result.output, "TSV")
                for role in ("review", "documentation"):
                    answer = agent_reply(role, "x" * 17000, **options)
                    self.assertEqual(answer, {"role": role, "length": 17000})
                with self.assertRaises(LlamaError):
                    agent_reply("review", "truncated", **options)
                for layers in (0, -1):
                    # Stub the device mounts as well as the model. This checks the
                    # worker protocol and model lifetime, never a hardware claim.
                    with patch("ai_buddy.llama._gpu_mounts"), patch("sys.stderr"):
                        if layers:
                            for role in ("review", "documentation"):
                                reply = agent_reply(role, "invented", **options, gpu_layers=layers)
                                self.assertEqual(reply, {"role": role, "length": 8})
                            self.assertEqual(clarify("Count samples?", **options, gpu_layers=layers).output, "TSV")
                        with clarification_session(**options, gpu_layers=layers) as ask:
                            self.assertEqual(ask("Count low DP?").goal, "Count samples 1")
                            self.assertEqual(ask("What about missing?", previous="low depth").goal,
                                             "Count samples 2")
                            self.assertEqual(ask("New topic").goal, "Count samples 3")
            self.assertEqual(model.read_bytes(), b"invented placeholder")
