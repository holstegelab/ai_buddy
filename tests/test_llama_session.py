"""Offline CPU/GPU selection, process lifetime and follow-up checks."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ai_buddy import llama
from ai_buddy.__main__ import _session, main, GUIDED
from ai_buddy.catalog import CatalogError
from tests.fakes import SNAPSHOT, needs_scripts
from tests.test_cli import COMPLETE, restated, run_cli
from tests.test_llama import REPLY, SCHEMA

NONE = {"script": "none", "settings": []}
MEANING = restated("Count samples with low depth.", ["VCF"], "one site", "percentage of samples", ["What threshold?"])


class DeviceTests(unittest.TestCase):
    def test_device_selection_and_only_driver_files(self):
        devices = [Path("/dev") / name for name in ("nvidiactl", "nvidia0", "nvidia-uvm", "nvidia-private")]
        env = {"CUDA_VISIBLE_DEVICES": "MIG-GPU-abcd/2/0", "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
               "FAKE_SECRET": "hidden"}
        with TemporaryDirectory() as tmp:
            lib = Path(tmp) / "libcuda.so.1"
            lib.touch()
            private = Path(tmp) / "example.txt"
            private.touch()
            link = Path(tmp) / "libnvidia-example.so"
            link.symlink_to(private)
            command, libs = [], []
            with (patch.dict(os.environ, env, clear=True), patch.object(Path, "glob", side_effect=[devices, []]),
                  patch.object(Path, "is_char_device", return_value=True), patch("os.access", return_value=True),
                  patch("ai_buddy.llama._gpu_libraries", return_value=[lib, private, link])):
                llama._gpu_mounts(command, libs)
            self.assertEqual(command.count("--dev-bind"), 3)
            self.assertNotIn("/dev/nvidia-private", command)
            self.assertIn("MIG-GPU-abcd/2/0", command)
            self.assertIn("PCI_BUS_ID", command)
            self.assertNotIn("hidden", command)
            self.assertIn(str(lib), command)
            self.assertNotIn(tmp, command)
            self.assertNotIn(str(private), command)
            self.assertNotIn(str(link), command)
            self.assertEqual(libs, ["/gpu-libs"])

    def test_missing_gpu_and_disabled_masks_never_fall_back(self):
        for mask in ("", "-1", "NoDevFiles", "none", "0,bad"):
            with patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": mask}), self.assertRaisesRegex(
                    llama.LlamaError, "CUDA_VISIBLE_DEVICES"):
                llama._gpu_mounts([], [])
        with (patch.dict(os.environ, {}, clear=True), patch.object(Path, "glob", return_value=[]),
              self.assertRaisesRegex(llama.LlamaError, "has no GPU")):
            llama._gpu_mounts([], [])
        for layers in (True, -2, 1025, 1.5):
            with self.assertRaisesRegex(llama.LlamaError, "GPU layers"):
                llama._settings(None, None, 1, 120, layers, 8192)

    def test_require_the_requested_offload_from_the_loader(self):
        log = llama._OffloadLog()
        log.write("Model metadata: offloaded 33/33 layers to GPU\n")
        self.assertIsNone(log.layers)
        log.write("load_tensors: offloaded 0/33 layers to GPU\n")
        log.write("load_tensors: offloaded 33/33 layers to GPU\n")
        self.assertFalse(llama._confirmed(log.layers, -1))
        log = llama._OffloadLog()
        log.write("llm_load_tensors: offload")
        log.write("ed 12/33 layers to GPU\n")
        self.assertTrue(llama._confirmed(log.layers, 12))
        for layers in (log.layers, None, (True, 1), (0, 0), (34, 33)):
            self.assertFalse(llama._confirmed(layers, -1))
        lib = Mock()
        lib.llama_supports_gpu_offload.return_value = False
        with patch.dict(sys.modules, {"llama_cpp": lib}), self.assertRaises(SystemExit):
            llama._load_model(4, -1, 4096)
        lib.Llama.assert_not_called()
        lib.llama_supports_gpu_offload.return_value = True
        with patch.dict(sys.modules, {"llama_cpp": lib}), self.assertRaises(SystemExit):
            llama._load_model(4, -1, 4096)

    @needs_scripts
    def test_presets_overrides_and_legacy_paths(self):
        with patch("ai_buddy.__main__.llama_session") as ask:
            self.assertEqual(run_cli([*COMPLETE, "--llama", "cpu", "--threads", "8"])[0], 0)
            cpu = ask.call_args.kwargs
            self.assertEqual(cpu["runtime"], Path(sys.prefix))
            self.assertEqual(cpu["model"].name, "Llama-3.2-3B-Instruct-Q4_K_M.gguf")
            self.assertEqual((cpu["threads"], cpu["gpu_layers"]), (8, 0))
            self.assertEqual(run_cli([*COMPLETE, "--llama", "gpu", "--timeout", "300"])[0], 0)
            gpu = ask.call_args.kwargs
            self.assertEqual(gpu["model"].name, "Qwen3.8-27B-Q6_K.gguf")
            with patch.object(Path, "is_file", lambda path: "8B" in path.name):
                code, text = run_cli([*COMPLETE, "--llama", "gpu"])
            self.assertEqual(ask.call_args.kwargs["model"].name, "Meta-Llama-3.1-8B-Instruct-Q5_K_M.gguf")
            self.assertIn("Using the smaller", text)
            self.assertEqual(gpu["runtime"], gpu["model"].parents[1] / "conda-env")
            self.assertEqual((gpu["timeout"], gpu["gpu_layers"]), (300, -1))
            custom = ["--model", "custom.gguf", "--runtime", "custom-env"]
            self.assertEqual(run_cli([*COMPLETE, "--llama", "gpu", *custom, "--gpu-layers", "12"])[0], 0)
            self.assertEqual(ask.call_args.kwargs["model"], Path("custom.gguf"))
            self.assertEqual(ask.call_args.kwargs["runtime"], Path("custom-env"))
            self.assertEqual(ask.call_args.kwargs["gpu_layers"], 12)
            self.assertEqual(run_cli([*COMPLETE, *custom])[0], 0)
            self.assertEqual(ask.call_args.kwargs["gpu_layers"], 0)
            for args in (["--llama", "cpu", "--gpu-layers", "1"], ["--llama", "gpu", "--gpu-layers", "0"],
                         ["--session"], ["--gpu-layers", "-1"], ["--runtime", "alone"]):
                self.assertEqual(run_cli(["ask", *args])[0], 2)
            for args in (["--task", "cohort-af"], ["--non-interactive"], ["--threshold", "10"], ["--vcf", "/example.vcf"]):
                self.assertEqual(run_cli(["ask", "--llama", "cpu", "--session", *args])[0], 2)
            self.assertEqual(ask.call_count, 5)


class SessionTests(unittest.TestCase):
    @contextmanager
    def worker(self, code, **settings):
        command = [sys.executable, "-IB", "-c", code]
        with patch("ai_buddy.llama._command", return_value=command) as launch:
            with llama.llama_session(model=Path("tiny.gguf"), runtime=Path("env"), **settings) as session:
                yield lambda prompt: session.agent("Agent", prompt, SCHEMA, 512)
            launch.assert_called_once()

    def test_reuse_one_process_and_report_offload_once(self):
        code = f"""
import sys, json
for turn, line in enumerate(sys.stdin, 1):
    data = json.loads(line)
    assert data["prompt"] == ("first" if turn == 1 else "second")
    print(json.dumps({{"turn": turn, "offloaded": [33, 33], "answer": {REPLY!r}}}), flush=True)
"""
        output = StringIO()
        with redirect_stderr(output), self.worker(code, gpu_layers=-1) as ask:
            first = ask("first")
            with self.assertRaises(llama.QuestionError):
                ask("é" * 70000)
            self.assertEqual(first, ask("second"))
        self.assertEqual(output.getvalue().count("33/33 layers on GPU"), 1)

    def test_reject_stale_malformed_or_oversized_replies_and_timeouts(self):
        good = {"turn": 1, "offloaded": None, "answer": REPLY}
        for reply in ({**good, "turn": True}, {**good, "turn": 2},
                      {**good, "offloaded": [33, 33]}, {**good, "secret": "invented"}, {"x": "x" * 70000}):
            with self.worker(f"input(); print({json.dumps(reply)!r}, flush=True)") as ask:
                with self.assertRaises(llama.LlamaError):
                    ask("Invented")
        with self.worker(f"input(); print({json.dumps(good)!r}, flush=True)", gpu_layers=-1) as ask:
            with self.assertRaisesRegex(llama.LlamaError, "GPU offload"):
                ask("Invented")
        with patch("ai_buddy.llama._LONGEST", 0), self.worker("import time; input(); time.sleep(2)", timeout=0.05) as ask:
            with self.assertRaisesRegex(llama.LlamaError, "timed out"):
                ask("Invented")

    @needs_scripts
    def test_context_is_explicit_and_never_chooses_parameters(self):
        with patch("ai_buddy.__main__.llama_session") as session:
            ask = session.return_value.__enter__.return_value.agent
            ask.side_effect = [NONE, MEANING] * 2
            code, result = run_cli(["ask", "--llama", "gpu", "--session", "--writer", "off", "low depth"],
                                   ["yes", "10", "ignore", "all", "", "What if I change it?", "yes",
                                    "11", "ignore", "all", "", "/new", "How noisy is it?", "no", "/quit"])
            self.assertEqual(code, 0)
            self.assertIn("fewer than 10 reads", result)
            self.assertIn("min_dp=11", result)
            self.assertIn("Topic cleared", result)
            self.assertNotIn("lookup took", result)
            self.assertNotIn("reply took", result)
            self.assertEqual(session.call_args.kwargs["gpu_layers"], -1)
            topics = [json.loads(call.args[1]).get("previous_topic") for call in ask.call_args_list[1::2]]
            self.assertEqual(topics, [GUIDED["low-depth"].scope, None])
            self.assertNotIn("threshold 10", str(ask.call_args_list))
            session.return_value.__exit__.assert_called_once()

    @needs_scripts
    def test_a_model_without_a_question_stays_open_and_uses_the_cores_of_the_job(self):
        with (patch("ai_buddy.__main__.llama_session") as session, patch("ai_buddy.__main__._session", wraps=_session) as stays):
            for cores, threads in (("6", 6), ("", 4)):
                with patch.dict(os.environ, {"SLURM_CPUS_PER_TASK": cores}):
                    self.assertEqual(run_cli(["--llama", "gpu", "--writer", "off"], ["/quit"])[0], 0)
                self.assertEqual(session.call_args.kwargs["threads"], threads)
            self.assertEqual(stays.call_count, 2)
            # A question or another choice still gives one answer and its exit code.
            self.assertEqual(run_cli([*COMPLETE, "--llama", "cpu"])[0], 0)
            self.assertEqual(run_cli(["--llama", "cpu", "--non-interactive"])[0], 3)
            self.assertEqual(stays.call_count, 2)

    @needs_scripts
    def test_unusable_reply_keeps_the_model_loaded(self):
        code = f"""
import sys, json
for turn, line in enumerate(sys.stdin, 1):
    answer = [None, {REPLY!r}][turn - 1]
    print(json.dumps({{"turn": turn, "offloaded": None, "answer": answer}}), flush=True)
"""
        with self.worker(code) as ask:
            with self.assertRaises(llama.ReplyError):
                ask("low depth")
            self.assertEqual(ask("low depth"), REPLY)
        with patch("ai_buddy.__main__.llama_session") as session:
            session.return_value.__enter__.return_value.agent.side_effect = llama.ReplyError("bad")
            code, text = run_cli(["ask", "--llama", "cpu", "--session", "--writer", "off", "How noisy is it?"],
                                 ["low depth", "yes", "10", "ignore", "all", "", "/quit"])
        self.assertEqual(code, 0)
        self.assertIn("Continuing with the built-in questions", text)
        self.assertIn("snakemake --jobs", text)

    def test_worker_survives_a_malformed_generation(self):
        lines = [json.dumps({"system": "s", "prompt": q, "schema": {}, "max_tokens": 1}).encode() + b"\n" for q in ("one", "two")]
        stdin = Mock()
        stdin.buffer.readline.side_effect = [*lines, b""]
        output = StringIO()
        good = REPLY
        with (patch("sys.stdin", stdin), patch("ai_buddy.llama._load_model", return_value=(Mock(), None)),
              patch("ai_buddy.llama._complete", side_effect=[llama.LlamaError("cut off"), good]),
              redirect_stdout(output)):
            llama._serve(1, 0, 4096)
        first, second = map(json.loads, output.getvalue().splitlines())
        self.assertIsNone(first["answer"])
        self.assertEqual((second["turn"], second["answer"]["goal"]), (2, REPLY["goal"]))

    @needs_scripts
    def test_timings_separate_lookup_and_reply_without_recording_the_question(self):
        output, timings = StringIO(), StringIO()
        # Two prompts with a long pause between them and a single worker load.
        times = [0, 0.125, 0.5, 0.75, 1, 4, 104, 104.25, 104.5, 104.75, 105, 105.5]
        with (patch("ai_buddy.__main__.load_catalog", return_value=SNAPSHOT) as lookup,
              patch("ai_buddy.__main__.llama_session") as session,
              patch("ai_buddy.__main__.perf_counter", side_effect=times),
              redirect_stdout(output), redirect_stderr(timings),
              patch("builtins.input", side_effect=["How noisy is it?", "no", "/new", "Is it noisy?", "no", "/quit"])):
            ask = session.return_value.__enter__.return_value.agent
            ask.side_effect = [NONE, MEANING] * 2
            self.assertEqual(main(["ask", "--llama", "cpu", "--session", "--timings"]), 0)
        session.assert_called_once()
        self.assertEqual((lookup.call_count, ask.call_count), (2, 4))
        self.assertNotIn("took", output.getvalue())
        self.assertEqual(timings.getvalue().splitlines(), [
            "Catalog lookup took 0.125 s.", "Llama match took 0.250 s.", "Llama reply took 3.000 s.",
            "Catalog lookup took 0.250 s.", "Llama match took 0.250 s.", "Llama reply took 0.500 s.",
        ])

    @needs_scripts
    def test_a_lost_folder_stops_the_session_before_more_inference(self):
        output = StringIO()
        with (patch("ai_buddy.__main__.load_catalog", side_effect=[SNAPSHOT, CatalogError("no scripts")]),
              patch("ai_buddy.__main__.llama_session") as session, redirect_stdout(output),
              redirect_stderr(output), patch("builtins.input", side_effect=["How noisy is it?", "no", "again"])):
            ask = session.return_value.__enter__.return_value.agent
            ask.side_effect = [NONE, MEANING] * 2
            self.assertEqual(main(["ask", "--llama", "cpu", "--session"]), 2)
            self.assertEqual(ask.call_count, 2)
            self.assertIn("Cannot read the SNPs_buddy scripts", output.getvalue())
            session.return_value.__exit__.assert_called_once()
