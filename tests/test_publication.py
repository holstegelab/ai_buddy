"""Use only local disposable repositories and synthetic examples."""

from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from ai_buddy.branch import BranchError
from ai_buddy.catalog import PILOT
from ai_buddy.github import _push
from ai_buddy.publication import (Publication, PublicationError, Publisher, URL, _export,
                                  _instructions, _with_history, attach_notes)
from ai_buddy.review import EXPECTED, ReviewError, review
from tests.fake_github import FakeGitHub
from tests.fakes import PrivatePilot, runtime, sample_patch


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.first = Publication("a" * 64, "ai-buddy/" + "a" * 20, "1" * 40, "0" * 40, 17, False)

    def test_requester_who_missed_the_second_revision_sees_both_warnings(self):
        # A transport with no methods ensures that reading a receipt never contacts GitHub.
        first = self.first
        publisher = Publisher(self.directory, object())
        self.assertIsNone(publisher.receipt(first.request_id))
        publisher._write(first)
        for revision in ("2" * 40, "3" * 40):
            publisher = Publisher(self.directory, object())
            old = publisher.receipt(first.request_id)
            pub = _with_history(replace(first, revision=revision, documented=True), old)
            publisher._write(pub)
        current = Publisher(self.directory, object()).receipt(first.request_id)
        self.assertEqual(current.previous, "2" * 40)
        self.assertEqual(current.superseded, ("2" * 40, first.revision))
        message = _instructions(current, None)
        for revision in current.superseded:
            self.assertEqual(message.count(f"Supersedes {revision}."), 1)
        self.assertNotIn(f"Supersedes {current.revision}", message)
        self.assertIn("repeat any affected checks", message)
        self.assertEqual(_with_history(replace(current, previous=None, earlier=()), current), current)
        restored = _with_history(first, current)
        self.assertEqual(restored.superseded, (current.revision, "2" * 40))

    def test_upgrade_an_old_receipt_and_reject_invalid_history(self):
        publisher = Publisher(self.directory, object())
        first = self.first
        second = replace(first, revision="2" * 40, previous=first.revision)
        legacy = asdict(second)
        del legacy["earlier"]
        record = self.directory / (first.request_id + ".json")
        record.write_text(json.dumps(legacy))
        loaded = publisher.receipt(first.request_id)
        self.assertEqual(loaded, second)
        third = _with_history(replace(first, revision="3" * 40), loaded)
        self.assertEqual(third.superseded, (second.revision, first.revision))
        with self.assertRaises(PublicationError):
            _with_history(replace(first, number=18), loaded)
        with self.assertRaises(PublicationError):
            publisher.receipt("../invalid")
        for bad in (None, "private", ["text"], [first.revision], [second.revision], [None]):
            record.write_text(json.dumps({**legacy, "earlier": bad}))
            with self.assertRaises(PublicationError):
                publisher.receipt(first.request_id)


class PublicationTests(PrivatePilot):
    def setUp(self):
        super().setUp()
        self.github = FakeGitHub(self.private, self.catalog, self.gap)
        self.directory = self.private / "publications"
        self.directory.mkdir(mode=0o700)
        self.publisher = Publisher(self.directory, self.github, catalog_path=self.pin)
        self.bad = self.branch.apply(sample_patch(self.source, wrong=True), self.gap.revision)
        self.good = self.branch.apply(sample_patch(self.source), self.bad)

    def test_clean_export_and_displayed_fetch_only(self):
        secret = self.branch.git("hash-object", "-w", "--stdin", data="local-only").strip()
        with _export(self.branch, self.good) as clean:
            self.assertNotEqual(clean, self.branch.git_dir)
            self.github.push(clean, self.branch.name, self.good, expected=None)
            # The wrong lease must not overwrite an existing branch.
            with self.assertRaises(OSError):
                _push(clean, self.branch.name, self.gap.revision, None, local=self.github.receiver.git_dir)
        self.assertEqual(self.github.head(self.branch.name), self.good)
        self.assertEqual(self.github.head("main"), self.gap.revision)
        for obj in (secret, self.bad):
            with self.assertRaises(BranchError):
                self.github.receiver.git("cat-file", "-t", obj)
        pub = Publication(self.gap.key, self.branch.name, self.good, self.gap.revision, 17, False)
        text = _instructions(pub, "/invented folder/quote's demo.vcf")
        self.assertIn("provisional, awaiting human review", text)
        self.assertEqual(text.count("denominator=observed"), 2)
        self.assertLess(text.index("--dry-run"), text.rindex("snakemake --cores"))
        self.assertNotIn(str(self.private), text)
        setup = text[text.index("candidate=$"):text.index("\n\nRun these")]
        self.assertIn(f"{URL}.git {self.good}", setup)
        # Execute only the displayed fetch and hash check, with file-only transport.
        setup = setup.replace(URL + ".git", self.github.receiver.git_dir.as_uri())
        subprocess.run(["bash", "-c", setup], cwd=self.private, check=True,
                       env={"PATH": "/usr/bin:/bin", "GIT_ALLOW_PROTOCOL": "file",
                            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"},
                       capture_output=True, timeout=15)
        fetched, = self.private.glob("candidate.*/candidate.git")
        code = replace(self.branch, git_dir=fetched).file(self.good, PILOT)
        self.assertEqual(code, self.branch.file(self.good, PILOT))

    def test_cannot_publish_using_mock_or_skipped_review(self):
        report = review(self.branch, test_runner=lambda source, mode: EXPECTED[mode])
        for bad in (report, replace(report, runner="bubblewrap"), None):
            with self.assertRaises(ReviewError):
                self.publisher.publish(self.catalog.repo, self.branch, bad)
        self.assertFalse(self.github.pushes)
        self.assertFalse(self.github.drafts)
        self.assertFalse(list(self.directory.glob("*.json")))

    def test_invalid_identifiers_and_channel_configuration(self):
        pub = Publication(self.gap.key, self.branch.name, self.good, self.gap.revision, 17, False)
        for changes in ({"number": True}, {"branch": "main"}, {"task": "private text"},
                        {"request_id": "b" * 64}, {"revision": "../local"}, {"previous": "text"}):
            with self.assertRaises(PublicationError):
                replace(pub, **changes)
        with self.assertRaises(PublicationError):
            Publisher(self.directory, None)
        self.directory.chmod(0o755)
        with self.assertRaises(PublicationError):
            Publisher(self.directory, self.github)

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1" and runtime(),
                         "requires isolated checks and AI_BUDDY_TEST_RUNTIME for fake publication")
    def test_real_review_then_retry_after_partial_publication(self):
        report = review(self.branch, runtime=runtime())
        self.assertTrue(report.passed, report.errors)

        def publish():
            return self.publisher.publish(self.catalog.repo, self.branch, report)

        self.github.main = "a" * 40
        with self.assertRaises(PublicationError):
            publish()
        self.github.main = None
        self.github.fail_push = True
        with self.assertRaises(OSError):
            publish()
        self.assertFalse(self.github.drafts)
        self.github.fail_push = False
        self.github.fail_after_creation = True
        with self.assertRaises(TimeoutError):
            publish()
        self.github.fail_after_creation = False
        pub = publish()
        self.assertFalse(pub.documented)
        self.assertEqual(pub.revision, self.good)
        self.publisher = Publisher(self.directory, self.github, catalog_path=self.pin)
        self.assertEqual(pub, publish())
        self.assertEqual(len(self.github.drafts), 1)
        self.assertEqual(len(self.github.pushes), 1)
        self.assertNotIn(str(self.private), str(self.github.drafts))
        self.assertIn(self.good, self.publisher.instructions(pub, self.branch, report))
        self.github.open = False
        with self.assertRaises(PublicationError):
            publish()
        with self.assertRaises(PublicationError):
            self.publisher.instructions(pub, self.branch, report)
        self.github.open = True
        self.branch.apply(sample_patch(self.source, wrong=True), self.good)
        with self.assertRaises(ReviewError):
            publish()
        self.assertEqual(len(self.github.pushes), 1)

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1" and runtime(),
                         "requires a second isolated review with AI_BUDDY_TEST_RUNTIME after notes")
    def test_documentation_and_final_review_on_same_pull_request(self):
        from unittest.mock import patch
        from ai_buddy.documentation import DocumentationError, draft_notes
        from tests.test_documentation import fake_reply

        report = review(self.branch, runtime=runtime())
        pub = self.publisher.publish(self.catalog.repo, self.branch, report)
        with patch("ai_buddy.documentation.agent_reply", return_value=fake_reply()):
            notes = draft_notes(self.branch, report, model=Path("fake"), runtime=Path("fake"))
        with self.assertRaises(PublicationError):
            attach_notes(self.branch, report, replace(notes, commit=self.bad))
        with self.assertRaises(DocumentationError):
            attach_notes(self.branch, report, replace(notes, text=notes.text + "private"))
        final = attach_notes(self.branch, report, notes)
        with self.assertRaises(ReviewError):
            self.publisher.publish(self.catalog.repo, self.branch, report)
        checked = review(self.branch, runtime=runtime())
        self.assertTrue(checked.passed, checked.errors)
        ready = self.publisher.publish(self.catalog.repo, self.branch, checked)
        self.assertTrue(ready.documented)
        self.assertEqual(ready.number, pub.number)
        self.assertEqual(ready.revision, final)
        self.assertEqual(ready.previous, self.good)
        self.assertEqual(ready.superseded, (self.good,))
        self.assertEqual(self.publisher.receipt(ready.request_id), ready)
        self.assertEqual(len(self.github.drafts), 1)
        self.assertEqual(self.github.pushes[-1], (self.branch.name, final, self.good))
        message = self.publisher.instructions(ready, self.branch, checked)
        self.assertIn("Supersedes " + self.good, message)
        with self.assertRaises(ReviewError):
            self.publisher.instructions(pub, self.branch, report)
