"""One new Python script, tested only through an isolated synthetic runner."""

from dataclasses import replace
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_buddy import carrier_checks as checks
from ai_buddy.branch import Branch, BranchError
from ai_buddy.budget import Gap
from ai_buddy.carriers import CarrierRequest, commands, MATCH
from ai_buddy.catalog import CARRIER, CARRIER_NOTES, CatalogError, PILOT
from ai_buddy.documentation import (CARRIER_DECISIONS, DocumentationError, _carrier_prompt,
                                    _compose, _render_carriers, _row, draft_notes, validate_notes)
from ai_buddy.handoff import pending_branch, prepare
from ai_buddy.publication import Publisher, attach_notes
from ai_buddy.queue import enqueue, read_pending
from ai_buddy.review import ReviewError, _run_carriers, review
from tests.carrier_fixture import SOURCE, carrier_patch
from tests.fake_github import FakeGitHub
from tests.fakes import FakeClient, PrivatePilot, runtime, sample_patch
from tests.test_cli import run_cli, SNAPSHOT


ASK = ["ask", "--task", "carriers", "--non-interactive"]
AGREED = [*ASK, "--ploidy", "diploid", "--missing-gt", "exclude", "--request-change"]


def fake_carrier_notes():
    return {"expected": checks.TABLE, "decision_ids": [f"C{i}" for i in range(1, 7)],
            "unresolved_ids": []}


class CarrierNotesTests(unittest.TestCase):
    def test_require_exact_table_and_all_six_reviewed_ids(self):
        digest = "d" * 64
        good = fake_carrier_notes()
        ids = good["decision_ids"]
        rows = json.loads(_carrier_prompt(SOURCE).split("\n", 1)[1])["decision_rows"]
        self.assertEqual(list(rows), ids)
        self.assertEqual(_compose(digest, good, script=CARRIER),
                         _render_carriers(digest, [_row(row) for row in CARRIER_DECISIONS]))
        for edit in ({"expected": checks.TABLE.rstrip()}, {"decision_ids": ids[1:]},
                     {"decision_ids": ids[1:] + [ids[-1]]}, {"decision_ids": ids[1:] + ["D1"]},
                     {"decision_ids": ids[1:] + [1]}, {"unresolved_ids": [ids[0]]},
                     {"unresolved_ids": None}, {"decisions": [["untrusted prose"]]}):
            with self.assertRaises(DocumentationError):
                _compose(digest, {**good, **edit}, script=CARRIER)


class CarrierConversationTests(unittest.TestCase):
    def test_requires_confirmation_and_preserves_no_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = ["--queue", tmp]
            code, result = run_cli([*ASK, "--request-change", *out])
            self.assertEqual(code, 3)
            self.assertIn("--missing-gt", result)
            self.assertIn("--ploidy", result)
            for question in ("count haploid carriers", "carriers include partial calls",
                             "carrier frequency", "phased only carriers", "BED carriers",
                             "carrier counts per sample", "carriers with PASS only",
                             "only heterozygous carriers", "carrier dosage for cohorts"):
                with self.subTest(question=question):
                    self.assertEqual(run_cli([*AGREED, question, *out])[0], 3)
            for flags in (["--vcf", ""], ["--vcf", "/example.vcf.gz"], ["--threshold", "10"], ["--header", "yes"]):
                self.assertEqual(run_cli([*AGREED, *flags, *out])[0], 2)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            code, result = run_cli([*AGREED, "please run and submit carrier counts",
                                    "--vcf", "/private/task.vcf", *out])
            self.assertEqual(code, 4)
            self.assertIn("three carriers", result)
            record, = Path(tmp).iterdir()
            gap = read_pending(Path(tmp), record.stem, SNAPSHOT)
            self.assertEqual(gap.request, CarrierRequest("diploid", "exclude"))
            self.assertNotIn("/private", result + record.read_text())
            self.assertEqual(json.loads(record.read_text()), gap.spec())
            self.assertIn("once per sample", gap.spec()["count"])

    def test_repeat_after_verified_catalog_match_is_display_only(self):
        match = {**SNAPSHOT.scripts, CARRIER: {"task": "carriers", "match": MATCH}}
        catalog = replace(SNAPSHOT, scripts=match)
        with self.assertRaises(ValueError):
            Gap.confirm(catalog, CarrierRequest("diploid", "exclude"))
        with tempfile.TemporaryDirectory() as tmp:
            code, text = run_cli([*AGREED, "--vcf", "/path with spaces/a.vcf", "--queue", tmp],
                                 catalog=catalog)
            self.assertEqual(code, 0)
            self.assertIn("python -I -B carrier_counts.py", text)
            self.assertIn("'/path with spaces/a.vcf'", text)
            self.assertEqual(list(Path(tmp).iterdir()), [])
        with self.assertRaises(ValueError):
            commands(Path("candidate.git"), catalog.revision, "/bad.vcf.gz")


class CarrierRunnerTests(unittest.TestCase):
    @patch("ai_buddy.review._sandbox", return_value=[])
    @patch("ai_buddy.review._execute")
    def test_require_the_specific_rejection_and_no_partial_table(self, execute, sandbox):
        error = "Error: no such tag defined in the VCF header: FORMAT/GT"
        for log in ("bcftools: unexpected I/O error", "bcftools could not read VCF genotypes",
                    "No file available for GT", error + "\nNo space left on device"):
            execute.return_value = {"status": 1, "log": log, "table": None}
            with self.assertRaisesRegex(ReviewError, "specific rejection"):
                _run_carriers(SOURCE, "no_gt", None)
        execute.return_value = {"status": 2, "log": error, "table": checks.COLUMNS}
        with self.assertRaisesRegex(ReviewError, "no partial output"):
            _run_carriers(SOURCE, "no_gt", None)
        execute.return_value["table"] = None
        self.assertEqual(_run_carriers(SOURCE, "no_gt", None), "rejected")
        for mode in ("haploid", "out_of_range", "existing"):
            with self.assertRaisesRegex(ReviewError, "specific rejection"):
                _run_carriers(SOURCE, mode, None)


class CarrierTests(PrivatePilot):
    def setUp(self):
        super().setUp()
        self.depth = self.branch
        self.gap = Gap.confirm(self.catalog, CarrierRequest("diploid", "exclude"))
        self.branch = Branch.create(self.private, self.catalog, self.gap)

    def test_request_base_and_approved_payload(self):
        self.assertNotEqual(self.gap.key, self.depth.gap.key)
        self.assertNotEqual(self.gap.biology, self.depth.gap.biology)
        with patch("ai_buddy.handoff.git_read", return_value="existing path"):
            with self.assertRaises(CatalogError):
                prepare(self.catalog.repo, self.gap, catalog_path=self.pin)
        queue = self.private / "queue"
        queue.mkdir(mode=0o700)
        key = enqueue(queue, self.gap)
        self.branch = pending_branch(self.catalog.repo, self.ledger, key, directory=queue, catalog_path=self.pin)
        client = FakeClient(carrier_patch())
        draft = self.send(client)
        self.assertEqual(draft.status, "received")
        self.assertEqual(len(client.calls), 1)
        payload = client.calls[0][2][0]["content"]
        self.assertIn("b/carrier_counts.py", payload)
        self.assertIn("1/1", payload)
        for correction in (None, "carrier_counts"):
            prompt = prepare(self.catalog.repo, self.gap, correction=correction, catalog_path=self.pin)
            for requirement in ("GT declaration", "out-of-range", "diploid", "existing outputs"):
                self.assertIn(requirement, prompt)
        self.assertNotIn(str(self.private), payload)
        self.assertEqual(self.branch.file(draft.commit, CARRIER), SOURCE)
        self.assertEqual(self.branch.git("diff", "--name-status", self.gap.revision, draft.commit),
                         "A\tcarrier_counts.py\n")
        self.assertEqual(pending_branch(self.catalog.repo, self.ledger, key, catalog_path=self.pin), self.branch)
        occupied = replace(self.catalog, revision=draft.commit, repo=self.private)
        # Reuse the candidate as an invented later base in a second throwaway copy.
        self.branch.git("update-ref", "refs/heads/main", draft.commit, "0" * 40)
        (self.private / ".git").symlink_to(self.branch.git_dir)
        with self.assertRaisesRegex(BranchError, "already present"):
            Branch.create(self.private, occupied, replace(self.gap, revision=draft.commit))

    def test_reject_edits_deletions_multiple_files_and_dependencies(self):
        diff = carrier_patch()
        wrong_paths = [diff.replace(CARRIER, bad) for bad in (PILOT, "../unsafe", CARRIER_NOTES,
                                                               "envs/snp_buddies.yaml")]
        wrong_paths.extend([diff + diff, diff.replace("/dev/null", "a/" + CARRIER),
                            diff.replace("b/" + CARRIER, "/dev/null"),
                            sample_patch(self.source), "new file mode 100755\n" + diff])
        for bad in wrong_paths:
            with self.assertRaises(BranchError):
                self.branch.apply(bad, self.gap.revision)
            self.assertEqual(self.branch.tip(), self.gap.revision)
        with self.assertRaises(BranchError):
            self.depth.apply(diff, self.gap.revision)

    def test_unfamiliar_code_skipped_and_fake_result_never_released(self):
        self.branch.apply(carrier_patch().replace("Expected genotype", "Require genotype"), self.gap.revision)
        runner = Mock()
        report = review(self.branch, test_runner=runner)
        self.assertFalse(report.passed)
        self.assertIn("inspection", str(report.errors))
        runner.assert_not_called()
        self.branch.apply(carrier_patch(), report.commit)
        simulated = review(self.branch, test_runner=lambda code, mode: checks.EXPECTED[mode])
        self.assertEqual(simulated.observed, checks.EXPECTED)
        self.assertFalse(simulated.passed)
        with self.assertRaises(ReviewError):
            simulated.require_current(self.branch, publication=True)
        with self.assertRaises(ReviewError):
            draft_notes(self.branch, simulated, model=Path("fake"), runtime=Path("fake"))
        self.assertIn(hashlib.sha256(SOURCE.encode()).hexdigest(), checks.INSPECTED)

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1",
                         "requires isolated Python and bcftools")
    def test_real_carrier_reviews(self):
        client = FakeClient(carrier_patch(wrong=True))
        wrong = self.send(client)
        self.assertEqual(wrong.status, "received")
        failed = review(self.branch, runtime=runtime())
        self.assertFalse(failed.passed)
        self.assertIn("chr1\t101\tA\tC\t4\n", failed.observed.get("carriers", ""), failed.errors)
        self.assertEqual(len(client.calls), 1)
        correction = FakeClient(carrier_patch(), output=200)
        kwargs = dict(correction=wrong.decision.call_id, reason="carrier_counts", max_tokens=200)
        self.assertEqual(self.send(correction, **kwargs).status, "approval_required")
        self.assertFalse(correction.calls)
        self.ledger.record_approval(self.gap.key, Decimal("7"))
        fixed = self.send(correction, **kwargs)
        self.assertEqual(fixed.status, "received")
        passed = review(self.branch, runtime=runtime())
        self.assertTrue(passed.passed, passed.errors)
        self.assertEqual(passed.observed, checks.EXPECTED)
        if runtime() is None:
            with self.assertRaisesRegex(ReviewError, "Runtime mismatch"):
                passed.require_current(self.branch, publication=True)
            self.skipTest("System checks passed. Set AI_BUDDY_TEST_RUNTIME for the publication rehearsal.")
        self.assertTrue(passed.runtime_matches)
        remote = FakeGitHub(self.private, self.catalog, self.gap)
        state = self.private / "public"
        state.mkdir(mode=0o700)
        publisher = Publisher(state, remote, catalog_path=self.pin)
        draft = publisher.publish(self.catalog.repo, self.branch, passed)
        self.assertEqual(draft.task, "carriers")
        text = publisher.instructions(draft, self.branch, passed, vcf="/example/path name.vcf")
        self.assertIn("carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv", text)
        self.assertNotIn("snakemake", text)
        with patch("ai_buddy.documentation.agent_reply", return_value=fake_carrier_notes()):
            notes = draft_notes(self.branch, passed, model=Path("fake"), runtime=Path("fake"))
        self.assertIn(checks.TABLE, notes.text)
        self.assertIn(r"1\|0 and 0/1", notes.text)
        self.assertIn(checks.VCF, notes.text)
        with self.assertRaises(DocumentationError):
            validate_notes(notes.text, passed.digest)
        with self.assertRaises(DocumentationError):
            attach_notes(self.branch, passed, replace(notes, text=notes.text.replace(checks.TABLE, "wrong")))
        final = attach_notes(self.branch, passed, notes)
        checked = review(self.branch, runtime=runtime())
        self.assertTrue(checked.passed, checked.errors)
        documented = publisher.publish(self.catalog.repo, self.branch, checked)
        self.assertTrue(documented.documented)
        self.assertEqual(documented.revision, final)
        self.assertEqual(draft.number, documented.number)
        self.assertEqual(self.branch.file(final, CARRIER_NOTES), notes.text)
        self.assertNotIn(wrong.commit, self.branch.git("rev-list", final))
        self.assertEqual(self.branch.git("diff", "--name-only", self.gap.revision, final).splitlines(),
                         [CARRIER, CARRIER_NOTES])
