from dataclasses import replace
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from ai_buddy import runner
from ai_buddy.catalog import CARRIER, PILOT, CatalogError
from ai_buddy.llama import LlamaError
from ai_buddy.review import (EXPECTED, Inspection, OUTPUT, ReviewError, Runtime, _diagnosed, _execute,
                             _probe, _run_synthetic, _runtime_matches, _sandbox, inspect_change,
                             review, run_synthetic)
from tests.fakes import PrivatePilot, runtime, sample_patch


class RunnerTests(unittest.TestCase):
    def test_require_the_advertised_tools(self):
        depth = Runtime("conda", "3.11.8", "1.17", "1.17", "7.32.4", "GNU Awk 5.2.1")
        self.assertTrue(_runtime_matches(depth, PILOT))
        for change in (dict(kind="system"), dict(python="3.12.2"), dict(bcftools="1.19"),
                       dict(htslib="1.19"), dict(snakemake="8.0.1"), dict(awk=None)):
            self.assertFalse(_runtime_matches(replace(depth, **change), PILOT))
        self.assertTrue(_runtime_matches(replace(depth, snakemake=None, awk=None), CARRIER))
        self.assertFalse(_runtime_matches(None, CARRIER))

    def test_versions_discard_raw_tool_output_and_reject_paths(self):
        for awk in ("mawk 1.3.4 20200120", "GNU Awk 5.2.1, API 3.2, PMA Avon 8-g1"):
            probes = [(0, "bcftools 1.17\nUsing htslib 1.17\n/private/prefix\n"),
                      (0, "7.32.4\n"), (0, awk + "\n")]
            with patch("ai_buddy.runner._run", side_effect=probes):
                versions = runner._versions(True)
            self.assertNotIn("/private", str(versions))
            self.assertIn(versions["awk"], ("mawk 1.3.4", "GNU Awk 5.2.1"))
            with patch("ai_buddy.review._sandbox", return_value=[]), \
                    patch("ai_buddy.review._execute", return_value=versions):
                self.assertEqual(_probe(None, PILOT).kind, "system")
                versions["bcftools"] = "/private/1.17"
                with self.assertRaisesRegex(ReviewError, "tool versions"):
                    _probe(None, PILOT)

    def test_combined_memory_and_threads_are_counted(self):
        for usage in (b"VmRSS: 600000 kB", b"Threads: 33"):
            status = Mock()
            status.read_bytes.return_value = usage
            with patch.object(Path, "glob", return_value=[status, status]), \
                    self.assertRaises(SystemExit) as failure:
                runner._check_group()
            self.assertEqual(failure.exception.code, runner.LIMIT_EXIT)

    def test_refuse_truncated_diagnostics_and_leftover_children(self):
        with patch("ai_buddy.runner.subprocess.Popen") as popen:
            child = popen.return_value.__enter__.return_value
            child.returncode = 1
            child.poll.return_value = 1
            with patch.object(Path, "glob", side_effect=[[], [Path("/proc/3")]]), \
                    self.assertRaisesRegex(ValueError, "unfinished subprocess"):
                runner._run(["example"])
            with patch.object(Path, "glob", return_value=[]), \
                    patch("ai_buddy.runner.os.fstat", return_value=Mock(st_size=8193)), \
                    self.assertRaisesRegex(ValueError, "incomplete diagnostic"):
                runner._run(["example"])


class ReviewTests(PrivatePilot):
    def apply(self, wrong=False):
        return self.branch.apply(sample_patch(self.source, wrong=wrong), self.branch.tip())

    def test_independent_comparison_and_provenance(self):
        wrong = self.apply(wrong=True)
        failed = review(self.branch, test_runner=lambda code, mode: EXPECTED["all"])
        self.assertFalse(failed.passed)
        self.assertEqual(failed.commit, wrong)
        self.assertIn("observed table", failed.errors[0])
        with self.assertRaises(ReviewError):
            failed.require_current(self.branch)
        correct = self.apply()
        simulated = review(self.branch, test_runner=lambda code, mode: EXPECTED[mode])
        self.assertFalse(simulated.passed)
        self.assertEqual(simulated.errors, ())
        self.assertEqual(simulated.runner, "simulation")
        for result in (simulated, replace(simulated, runner="bubblewrap")):
            with self.assertRaises(ReviewError):
                result.require_current(self.branch, publication=True)
        reports = list(self.branch.git_dir.parent.glob("review-*.json"))
        self.assertEqual(len(reports), 2)
        records = {data["commit"]: data for data in (json.loads(p.read_text()) for p in reports)}
        self.assertEqual(records[wrong]["observed"]["observed"], EXPECTED["all"])
        self.assertEqual(records[correct]["expected"], EXPECTED)
        self.assertFalse(records[correct]["passed"])
        self.assertEqual(records[correct]["base"], self.gap.revision)
        self.assertEqual(records[correct]["observed"]["observed"].splitlines()[1:],
                         ["chr1\t102\t0\tNA", "chr1\t103\t2\t66.67%", "chr1\t103\t1\t100.00%"])

    def test_reject_uninspected_source_before_execution(self):
        changed = sample_patch(self.source).replace("Invalid denominator", "Different message")
        self.branch.apply(changed, self.branch.tip())
        runner = Mock()
        result = review(self.branch, test_runner=runner)
        self.assertFalse(result.passed)
        self.assertIn("skipped", result.errors[0])
        runner.assert_not_called()
        with patch("ai_buddy.review.subprocess.run") as execute:
            with self.assertRaises(ReviewError):
                run_synthetic(self.source, "observed")
            execute.assert_not_called()

    @patch("ai_buddy.review.agent_reply")
    def test_new_diff_requires_both_inspections_for_the_exact_revision(self, agent):
        diff = sample_patch(self.source).replace("Invalid denominator", "Different message")
        commit = self.branch.apply(diff, self.gap.revision)
        runner = Mock(side_effect=lambda code, mode: EXPECTED[mode])
        opts = dict(test_runner=runner, model=Path("demo.gguf"), llama_runtime=Path("runtime"))
        digest = review(self.branch, **opts).digest
        token = Inspection(commit, digest)
        for stale in (replace(token, commit="1" * 40), replace(token, digest="f" * 64)):
            self.assertTrue(review(self.branch, inspection=stale, **opts).errors)
        agent.assert_not_called()
        answer = {"safe_to_test": True, "concerns": [], "expected": EXPECTED}
        agent.side_effect = [LlamaError("unavailable"), {"safe_to_test": True},
                             dict(answer, safe_to_test=1), dict(answer, concerns=["uncertain"]),
                             dict(answer, expected={"all": EXPECTED["all"]}), answer]
        for _ in range(5):
            self.assertTrue(review(self.branch, inspection=token, **opts).errors)
        runner.assert_not_called()
        simulated = review(self.branch, inspection=token, **opts, llama_threads=3, llama_timeout=300, gpu_layers=-1)
        self.assertEqual(simulated.errors, ())
        self.assertFalse(simulated.passed)
        self.assertEqual(runner.call_count, 2)
        role, prompt = agent.call_args.args
        self.assertEqual(agent.call_args.kwargs["threads"], 3)
        self.assertEqual(agent.call_args.kwargs["timeout"], 300)
        self.assertEqual(agent.call_args.kwargs["gpu_layers"], -1)
        self.assertEqual(role, "review")
        self.assertIn("Different message", prompt)
        self.assertNotIn(str(self.private), prompt)
        self.branch.add_notes(commit, "# Updated notes\n")
        self.assertTrue(review(self.branch, inspection=token, **opts).errors)
        self.assertEqual(runner.call_count, 2)

    def test_input_changes_and_dry_run_output_are_failures(self):
        source = self.branch.file(self.apply(), PILOT)
        for name in (PILOT, "demo.vcf", OUTPUT):
            def tamper(work, runtime):
                if name != OUTPUT:
                    (work / name).write_bytes(b"changed")
                return ["fake"]

            with patch("ai_buddy.review._sandbox", side_effect=tamper), \
                    patch("ai_buddy.review.subprocess.run") as execute:
                reply = {"status": 0, "log": "", "table": "changed" if name == OUTPUT else None}
                execute.return_value = Mock(returncode=0, stdout=json.dumps(reply).encode())
                with self.assertRaisesRegex(ReviewError, "input changed|dry run produced"):
                    run_synthetic(source, "all")
                execute.assert_called_once()
                self.assertIn("--dry-run", execute.call_args.args[0])
                self.assertEqual(execute.call_args.kwargs["env"], {})

    def test_bad_settings_need_specific_rejection_before_explicit_all(self):
        source = inspect_change(self.branch, self.apply())
        echo = b"Command snakemake --config denominator=invalid failed\nMissingInputException: demo.vcf"
        self.assertFalse(_diagnosed(echo, False))
        self.assertFalse(_diagnosed(echo.replace(b"invalid", b"observed"), True))
        self.assertFalse(_diagnosed(b"Read-only file system: demo.region", True))
        self.assertFalse(_diagnosed(b"Cannot read demo.region for observed", True))
        self.assertFalse(_diagnosed(b"observed region requires a readable BED", True))
        self.assertFalse(_diagnosed(b"Invalid denominator\nPermission denied", False))
        self.assertFalse(_diagnosed(b"only demo.region could be observed", True))
        self.assertTrue(_diagnosed(b"observed denominator requires whole-file mode", True))
        self.assertTrue(_diagnosed(b"observed cannot be used with region mode", True))
        self.assertTrue(_diagnosed(b"denominator must be all or observed", False))

        def fake_prefix(work, runtime):
            self.assertEqual((work / "demo.bed").read_text(), "chr1\t100\t103\n")
            return [work]

        def reject(args, timeout):
            if "denominator=all" not in args:
                self.assertIn("--dry-run", args)
                return {"status": 1, "log": "Invalid denominator or unsupported region", "table": None}
            return {"status": 0, "log": "", "table": None if "--dry-run" in args else EXPECTED["all"]}

        with patch("ai_buddy.review._sandbox", side_effect=fake_prefix), \
                patch("ai_buddy.review._execute") as execute:
            for value in (0, 1):
                execute.return_value = {"status": value, "log": "unrelated failure", "table": None}
                with self.assertRaisesRegex(ReviewError, "unsupported settings"):
                    _run_synthetic(source, "explicit_all", None, None)
            execute.side_effect = [{"status": 1, "log": message, "table": None}
                                   for message in ("Invalid denominator", "Read-only file system: demo.region")]
            with self.assertRaisesRegex(ReviewError, "unsupported settings"):
                _run_synthetic(source, "explicit_all", None, None)
            execute.side_effect = reject
            self.assertEqual(_run_synthetic(source, "explicit_all", None, None), EXPECTED["all"])
            self.assertIn("region=demo.bed", execute.call_args_list[-3].args[0])
            self.assertIn("--dry-run", execute.call_args_list[-2].args[0])
            self.assertNotIn("--dry-run", execute.call_args.args[0])

    @unittest.skipUnless(Path("/usr/bin/awk").is_file(), "requires system awk")
    @patch("ai_buddy.review.shutil.which", return_value="/usr/bin/bwrap")
    def test_runtime_cannot_escape_or_fall_back_to_system_tools(self, which):
        runtime = self.private / "runtime"
        for directory in ("bin", "lib", "conda-meta"):
            (runtime / directory).mkdir(parents=True)
        with self.assertRaises(ReviewError):
            _sandbox(self.private, runtime)
        for tool in ("snakemake", "bcftools", "python"):
            path = runtime / "bin" / tool
            path.touch(mode=0o700)
        cmd = _sandbox(self.private, runtime)
        self.assertIn("/tools/awk", cmd)
        self.assertIn("--unshare-all", cmd)
        self.assertNotIn("--bind", cmd)
        self.assertEqual(cmd.count("--size"), 3)
        self.assertLess(cmd.index("/tmp"), cmd.index(str(runtime / "bin")))
        self.assertIn(f"/tools:{runtime}/bin:/usr/bin:/bin", cmd)
        path.rename(self.private / "outside")
        path.symlink_to(self.private / "outside")
        with self.assertRaises(ReviewError):
            _sandbox(self.private, runtime)

    def test_unavailable_sandbox_and_mid_review_update(self):
        self.apply()
        with patch("ai_buddy.review.check_base", side_effect=CatalogError("invalid base")), \
                patch("ai_buddy.review._probe") as probe:
            self.assertIn("invalid base", review(self.branch).errors[0])
            probe.assert_not_called()
        with patch("ai_buddy.review._sandbox", side_effect=ReviewError("bubblewrap unavailable")):
            report = review(self.branch)
        self.assertFalse(report.passed)
        self.assertEqual(len(report.errors), 1)
        self.assertIn("bubblewrap unavailable", report.errors[0])

        def update_during_review(source, mode):
            if mode == "all":
                self.apply(wrong=True)
            return EXPECTED[mode]

        stale = review(self.branch, test_runner=update_during_review)
        self.assertFalse(stale.passed)
        self.assertIn("Branch changed during review", stale.errors)

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1",
                         "opt in to isolated Snakemake and bcftools integration")
    def test_real_synthetic_workflow(self):
        self.apply(wrong=True)
        failed = review(self.branch, runtime=runtime())
        self.assertEqual(failed.observed.get("observed"), EXPECTED["all"], failed.errors)
        self.assertFalse(failed.passed)
        self.apply()
        passed = review(self.branch, runtime=runtime())
        self.assertEqual(passed.errors, ())
        self.assertEqual(passed.observed, EXPECTED)
        self.assertEqual(passed.runner, "bubblewrap")
        self.assertTrue(passed.passed)
        self.assertEqual(passed.runtime.kind, "conda" if runtime() else "system")
        reports = list(self.branch.git_dir.parent.glob("review-*.json"))
        record, = (r for r in map(json.loads, (p.read_text() for p in reports)) if r["passed"])
        self.assertEqual(record["runtime"]["bcftools"], passed.runtime.bcftools)
        self.assertEqual(record["runtime_matches"], passed.runtime_matches)
        self.assertEqual(record["limits"], runner.LIMITS)
        self.assertEqual(record["explicit_all"], {"observed": EXPECTED["all"],
                                                   "expected": EXPECTED["all"],
                                                   "invalid_settings_rejected": True})
        if runtime():
            self.assertNotIn(str(runtime()), json.dumps(record))
            self.assertTrue(passed.runtime_matches)
            passed.require_current(self.branch, publication=True)
        else:
            self.assertFalse(passed.runtime_matches)
            with self.assertRaisesRegex(ReviewError, "Runtime mismatch"):
                passed.require_current(self.branch, publication=True)
        with self.assertRaises(ReviewError):
            replace(passed).require_current(self.branch, publication=True)
        self.branch.add_notes(passed.commit, "# Synthetic notes\n")
        with self.assertRaises(ReviewError):
            passed.require_current(self.branch)

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1",
                         "requires isolated Python and an analysis runtime")
    def test_log_limit_blocks_release(self):
        self.apply()

        def overflow(source, mode, prefix, environment):
            command = [*_sandbox(None, prefix), OUTPUT, mode, "python" if prefix else "python3",
                       "-I", "-B", "-c", "print('x' * 300000)"]
            return _execute(command, 10)

        with patch("ai_buddy.review._run_synthetic", side_effect=overflow):
            failed = review(self.branch, runtime=runtime())
        self.assertIn("resource limit", failed.errors[0])
        self.assertFalse(failed.passed)
        with self.assertRaises(ReviewError):
            failed.require_current(self.branch, publication=True)
