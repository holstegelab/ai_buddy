"""Optional Linux check of the actual worker and mounts, without a model."""

import os
from pathlib import Path
import shutil
import sys
import sysconfig
import tempfile
import unittest
from unittest.mock import patch

from ai_buddy.llama import ReplyError, llama_session


# Only the model API is replaced. Let the production worker validate its
# read-only mounts and exercise JSON and process boundaries.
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
        self.context = kwargs["n_ctx"]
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
        assert options["response_format"]["schema"]["required"] == ["code"]
        result = {"agent": system, "length": len(question), "context": self.context, "turn": self.turn}
        finish = "length" if question == "truncated" else "stop"
        return {"choices": [{"finish_reason": finish, "message": {"content": json.dumps(result)}}]}
'''


class IsolatedWorker(unittest.TestCase):
    def test_one_session_with_separate_agents_and_a_truncated_reply(self):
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
                for layers in (0, -1):
                    # Stub the device mounts as well as the model. This checks the
                    # worker protocol and model lifetime, never a hardware claim.
                    with (patch("ai_buddy.llama._gpu_mounts"), patch("sys.stderr"),
                          llama_session(**options, gpu_layers=layers, context=32768) as session):
                        schema = {"type": "object", "required": ["code"]}
                        self.assertEqual(session.agent("Agent one", "x" * 60000, schema, 8192),
                                         {"agent": "Agent one", "length": 60000, "context": 32768, "turn": 1})
                        with self.assertRaises(ReplyError):
                            session.agent("Agent two", "truncated", schema, 10)
                        reply = session.agent("Agent two", "y", schema, 10)
                        self.assertEqual((reply["agent"], reply["turn"]), ("Agent two", 3))
            self.assertEqual(model.read_bytes(), b"invented placeholder")
