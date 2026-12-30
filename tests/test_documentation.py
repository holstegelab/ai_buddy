"""Use invented records, private branches and a fake local documentation session."""

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import subprocess
import unittest
from unittest.mock import Mock, patch

from ai_buddy.branch import NOTES
from ai_buddy.catalog import ENV_FILE, PILOT
from ai_buddy.documentation import (DECISIONS, DocumentationError, _compose, _prompt, _render, _row,
                                    draft_notes, validate_notes)
from ai_buddy.publication import PublicationError, attach_notes
from ai_buddy.review import EXPECTED, OUTPUT, ReviewError, VCF, review
from tests.fakes import PrivatePilot, runtime, sample_patch


def fake_reply():
    return {"default": "all", "empty": "NA", "expected": dict(EXPECTED),
            "decision_ids": [f"D{i}" for i in range(9, 0, -1)], "unresolved_ids": []}


LOCAL = {"model": Path("example.gguf"), "runtime": Path("example-runtime")}


class NotesTests(unittest.TestCase):
    def test_examples_are_the_reviewed_inputs_commands_and_tables(self):
        digest = "d" * 64
        reply = fake_reply()
        rows = json.loads(_prompt("example").split("\n", 1)[1])["decision_rows"]
        self.assertEqual(list(reversed(rows)), reply["decision_ids"])
        text = _compose(digest, reply)
        self.assertEqual(text, _render(digest, [_row(row) for row in reversed(DECISIONS)]))
        self.assertIn(VCF, text)
        self.assertIn("chr1\t101\t1\t33.33%", text)
        self.assertIn("chr1\t101\t1\t50.00%", text)
        self.assertIn("chr1\t102\t0\tNA", text)
        self.assertEqual(text.count("chr1\t103\t2\t66.67%"), 2)
        self.assertIn("| Choice | Reason | Effect |", text)
        lines = [shlex.split(line) for line in text.splitlines() if line.startswith("snakemake ")]
        args = ["snakemake", "--cores", "1", "--snakefile", PILOT]
        self.assertEqual(lines, [
            [*args, *options, OUTPUT, "--config", "vcf=demo.vcf", *config]
            for config in ([], ["denominator=observed"]) for options in (["--dry-run"], [])
        ])
        for bad in (text.replace("33.33%", "50.00%"), text.replace("--dry-run", ""),
                    text.replace("denominator=observed", "denominator=all"),
                    text.replace(digest, "a" * 64), text + "Unreviewed text\n"):
            with self.assertRaises(DocumentationError):
                validate_notes(bad, digest)

    def test_reject_unknown_text_wrong_biology_and_missing_decisions(self):
        good = fake_reply()
        ids = good["decision_ids"]
        for edit in ({"default": "observed"}, {"empty": "0"}, {"expected": {}},
                     {"expected": {**EXPECTED, "observed": EXPECTED["observed"].rstrip()}},
                     {"notes": "unexpected field"}, {"decision_ids": ids[1:]},
                     {"decision_ids": ids[1:] + [ids[-1]]}, {"decision_ids": ids[1:] + ["C1"]},
                     {"decision_ids": ids[1:] + [[]]}, {"unresolved_ids": [ids[0]]},
                     {"unresolved_ids": None}, {"decisions": [["untrusted prose"]]}):
            with self.assertRaises(DocumentationError):
                _compose("d" * 64, {**good, **edit})
        del good["unresolved_ids"]
        with self.assertRaises(DocumentationError):
            _compose("d" * 64, good)


class DocumentationTests(PrivatePilot):
    def setUp(self):
        super().setUp()
        self.commit = self.branch.apply(sample_patch(self.source), self.branch.tip())
        self.digest = sha256(self.branch.file(self.commit, PILOT).encode()).hexdigest()

    def test_fixed_setup_exports_only_pinned_files(self):
        # This block comes entirely from the hard-coded template. No model,
        # workflow, conda or analysis command is executed here.
        setup = _render(self.digest, []).split("```bash\n", 1)[1].split("```", 1)[0]
        subprocess.run(["bash", "--noprofile", "--norc", "-ec", setup], check=True,
                       env={"HOME": str(self.private), "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"},
                       cwd=self.private, input=str(self.branch.git_dir) + "\n",
                       text=True, capture_output=True, timeout=10)
        work, = self.private.glob("low_dp.*")
        for name in (PILOT, ENV_FILE):
            self.assertEqual((work / name).read_text(), self.branch.file(self.commit, name))
        self.assertEqual(self.branch.tip(), self.commit)

    @patch("ai_buddy.documentation.agent_reply")
    def test_no_session_or_commit_from_simulated_pass(self, agent):
        simulation = review(self.branch, test_runner=lambda code, mode: EXPECTED[mode])
        with self.assertRaises(ReviewError):
            draft_notes(self.branch, simulation, **LOCAL)
        agent.assert_not_called()
        self.assertEqual(self.branch.tip(), self.commit)

    def test_bad_notes_skip_candidate_execution(self):
        stale = _compose("a" * 64, fake_reply())
        self.branch.add_notes(self.commit, stale)
        runner = Mock()
        result = review(self.branch, test_runner=runner)
        runner.assert_not_called()
        self.assertIn("documentation", result.errors[0])

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1",
                         "opt in to real isolated Snakemake and a fake documentation agent")
    @patch("ai_buddy.documentation.agent_reply")
    def test_document_and_recheck_final_candidate(self, agent):
        original = review(self.branch, runtime=runtime())
        self.assertTrue(original.passed, original.errors)
        agent.return_value = fake_reply()
        notes = draft_notes(self.branch, original, **LOCAL, threads=2, timeout=300, gpu_layers=12)
        self.assertEqual(agent.call_args.kwargs["threads"], 2)
        self.assertEqual(agent.call_args.kwargs["timeout"], 300)
        self.assertEqual(agent.call_args.kwargs["gpu_layers"], 12)
        role, prompt = agent.call_args.args
        self.assertEqual(role, "documentation")
        self.assertNotIn(str(self.private), prompt)
        self.assertEqual(notes.commit, self.branch.tip())
        with self.assertRaises(PublicationError):
            attach_notes(self.branch, original, replace(notes, commit="1" * 40))
        final = attach_notes(self.branch, original, notes)
        self.assertEqual(self.branch.file(final, NOTES), notes.text)
        with self.assertRaises(ReviewError):
            original.require_current(self.branch)
        current = review(self.branch, runtime=runtime())
        if runtime() is None:
            with self.assertRaisesRegex(ReviewError, "Runtime mismatch"):
                current.require_current(self.branch, publication=True)
        else:
            current.require_current(self.branch, publication=True)
        for table in current.observed.values():
            self.assertIn(table, notes.text)

        def change_during_session(*args, **kwargs):
            self.branch.apply(sample_patch(self.source, wrong=True), final)
            return fake_reply()

        agent.side_effect = change_during_session
        with self.assertRaises(ReviewError):
            draft_notes(self.branch, current, **LOCAL)
        self.assertFalse(self.branch.notes_current(self.branch.tip()))
        self.assertEqual(self.branch.file(self.branch.tip(), NOTES), notes.text)
