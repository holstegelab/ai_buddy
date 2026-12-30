"""Rehearse the full loop in disposable repositories. No live services or user inputs."""

from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from io import StringIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_buddy.__main__ import main
from ai_buddy.budget import Gap
from ai_buddy.carriers import CarrierRequest
from ai_buddy.catalog import CATALOG, CARRIER, CatalogError, PILOT, load_catalog
from ai_buddy.documentation import DocumentationError, draft_notes
from ai_buddy.github import GitHub, Rejected
from ai_buddy.handoff import OBSERVED, dispatch, pending_branch
from ai_buddy.notifications import Notifications, Reviewer
from ai_buddy.publication import Publisher, attach_notes
from ai_buddy.queue import read_pending
from ai_buddy.review import ReviewError, review
from ai_buddy.rollout import refresh_catalog
from tests.carrier_fixture import carrier_patch
from tests.fake_github import FakeGitHub
from tests.fakes import FakeClient, PrivatePilot, TEST_RATES, runtime, sample_patch
from tests.test_carriers import AGREED, fake_carrier_notes
from tests.test_cli import CHANGE, COMPLETE
from tests.test_documentation import fake_reply


def ask(repo, pin, flags, expected):
    out = StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        result = main([*flags, "--repo", str(repo), "--catalog", str(pin)])
    if result != expected:
        raise AssertionError(f"Expected {expected}, got {result}: {out.getvalue()}")
    return out.getvalue()


def merged_snapshot(remote, directory, pub, tree):
    """Model the local copy of a human squash commit using only test Git objects."""
    receiver = remote.receiver
    commit = receiver.git("commit-tree", tree, "-p", pub.base, "-m", "Synthetic human event").strip()
    receiver.git("update-ref", "refs/heads/main", commit, remote.head("main"))
    if not (directory / ".git").is_symlink():
        (directory / ".git").symlink_to(receiver.git_dir)
    return commit


def human_evidence(pub, revision, approved):
    """Mock only the API responses, keeping the real approval and merge checks."""
    repo = {"full_name": pub.repository}
    main = {"sha": revision}
    data = {
        f"/pulls/{pub.number}": {
            "number": pub.number, "state": "closed", "merged": True, "draft": False,
            "merged_at": "2026-12-01T10:00:00Z", "merged_by": {"type": "User"},
            "merge_commit_sha": revision,
            "base": {"repo": repo, "ref": "main", "sha": revision},
            "head": {"repo": repo, "ref": pub.branch, "sha": pub.revision},
        },
        "/branches/main": {"name": "main", "protected": True, "commit": main},
        f"/pulls/{pub.number}/reviews?per_page=100&page=1": [
            {"user": {"login": "Demo", "type": "User"}, "submitted_at": "2026-12-01T09:00:00Z",
             "state": "APPROVED" if approved else "CHANGES_REQUESTED", "commit_id": pub.revision}
        ],
        "/git/ref/heads/main": {"ref": "refs/heads/main", "object": {"type": "commit", **main}},
    }
    return lambda path, *, missing=False: data[path]


class IntegrationTests(PrivatePilot):
    def setUp(self):
        super().setUp()
        self.queue = self.private / "queue"
        self.queue.mkdir(mode=0o700)
        self.public = self.private / "receipts"
        self.public.mkdir(mode=0o700)
        self.db = self.private / "notifications.sqlite"
        self.notifications = Notifications(self.db)

    def _installed_commands(self, repo, pin, updated):
        """Start a new CLI from a disposable installation with the proposed default pin."""
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            package = root / "assistant" / "ai_buddy"
            package.mkdir(parents=True)
            for source in CATALOG.parent.glob("*.py"):
                shutil.copyfile(source, package / source.name)
            shutil.copyfile(pin, package / "catalog.yaml")
            (root / "SNPs_buddy").symlink_to(repo, target_is_directory=True)
            for flags, matched in ((COMPLETE, True), (CHANGE, "observed" in updated.scripts[PILOT]),
                                   (AGREED, CARRIER in updated.scripts)):
                result = subprocess.run(
                    [sys.executable, "-Bs", "-m", "ai_buddy", *flags], cwd=package.parent,
                    env={"HOME": work, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                    capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                )
                self.assertEqual(result.returncode, 0 if matched else 4, result.stderr)
                self.assertIn(updated.revision, result.stdout)
                self.assertEqual("Local specification" in result.stdout, not matched)

    def test_existing_ambiguous_and_exhausted_budget(self):
        with patch("ai_buddy.github.HTTPSConnection", side_effect=AssertionError("network")):
            flags = [*COMPLETE, "--request-change", "--queue", str(self.queue)]
            result = ask(self.catalog.repo, self.pin, flags, 0)
            self.assertIn("33.33%", result)
            self.assertIn("--dry-run", result)
            ambiguous = [*COMPLETE[:-3], "--non-interactive", "--request-change", "--queue", str(self.queue)]
            self.assertIn("--denominator", ask(self.catalog.repo, self.pin, ambiguous, 3))
            self.assertEqual(list(self.queue.iterdir()), [])
            self.assertIn("Queued locally", ask(self.catalog.repo, self.pin, [*CHANGE, "--queue", str(self.queue)], 4))
            branch = pending_branch(self.catalog.repo, self.ledger, self.gap.key, directory=self.queue,
                                    catalog_path=self.pin)
            self.ledger.set_month("2026-12", allowance=Decimal("1000"), other=Decimal("100"))
            client = FakeClient(sample_patch(self.source))
            outcome = dispatch(self.catalog.repo, branch, self.ledger, client=client, rates=TEST_RATES,
                               max_tokens=800, margin=Decimal("0.50"), catalog_path=self.pin)
            self.assertEqual(outcome.status, "monthly_limit")
            self.assertEqual(client.calls + client.counts, [])
            self.assertEqual(branch.tip(), branch.gap.revision)
            self.assertIn("33.33%", ask(self.catalog.repo, self.pin, COMPLETE, 0))

    def _exercise(self, name, number, request, flags, make_patch, notes_reply):
        root = self.private / name
        root.mkdir(mode=0o700)
        gap = Gap.confirm(self.catalog, request, empty="NA" if name == "depth" else None)
        output = ask(self.catalog.repo, self.pin, [*flags, "--queue", str(self.queue)], 4)
        self.assertIn(gap.key, output)
        branch = pending_branch(self.catalog.repo, self.ledger, gap.key,
                                directory=self.queue, catalog_path=self.pin)
        self.assertEqual(branch.gap, gap)
        remote = FakeGitHub(root, self.catalog, gap, number=number)
        publisher = Publisher(self.public, remote, catalog_path=self.pin)

        def send(client, prior=None):
            return dispatch(self.catalog.repo, branch, self.ledger, client=client, rates=TEST_RATES,
                            max_tokens=800 if prior is None else 200, correction_of=prior,
                            correction_reason=("depth_counts" if name == "depth" else "carrier_counts") if prior else None,
                            margin=Decimal("0.50"), catalog_path=self.pin)

        wrong = FakeClient(make_patch(True))
        failed_draft = send(wrong)
        self.assertEqual(failed_draft.status, "received")
        failed = review(branch, runtime=runtime())
        self.assertFalse(failed.passed)
        self.assertIn("differs", str(failed.errors))
        with self.assertRaises(ReviewError):
            publisher.publish(self.catalog.repo, branch, failed)
        self.assertFalse(remote.pushes)
        self.assertEqual(send(wrong).status, "duplicate")
        self.assertEqual(len(wrong.calls), 1)
        client = FakeClient(make_patch(False), output=200)
        prior = failed_draft.decision.call_id
        blocked = send(client, prior)
        self.assertEqual((blocked.status, blocked.decision.projected), ("approval_required", Decimal("7")))
        self.assertFalse(client.calls)
        self.ledger.record_approval(blocked.decision.request_id, Decimal("7"))
        corrected = send(client, prior)
        self.assertEqual(corrected.status, "received")
        checked = review(branch, runtime=runtime())
        self.assertTrue(checked.passed, checked.errors)
        draft = publisher.publish(self.catalog.repo, branch, checked)
        instructions = publisher.instructions(draft, branch, checked, vcf="/example/new data.vcf")
        self.assertIn("provisional, awaiting human review", instructions)
        self.assertIn(corrected.commit, instructions)
        self.assertNotIn(failed.commit, remote.receiver.git("rev-list", draft.revision))
        self.assertNotIn("new data", str(remote.drafts))
        self.assertEqual(self.notifications.select(draft, Reviewer("Demo", "demo@example.invalid")), "selected")
        mailer = Mock()
        self.assertEqual(self.notifications.draft(draft, remote, mailer), "accepted")
        self.assertEqual(self.notifications.ready(draft, remote), "not_ready")
        with patch("ai_buddy.documentation.agent_reply", return_value=notes_reply) as local:
            notes = draft_notes(branch, checked, model=Path("invented.gguf"), runtime=Path("invented"))
        self.assertEqual(local.call_args.args[0], "documentation")
        attach_notes(branch, checked, notes)
        final_check = review(branch, runtime=runtime())
        self.assertTrue(final_check.passed, final_check.errors)
        pub = publisher.publish(self.catalog.repo, branch, final_check)
        self.assertEqual(pub.previous, draft.revision)
        self.assertIn("Supersedes " + draft.revision, publisher.instructions(pub, branch, final_check))
        self.assertEqual(self.notifications.ready(pub, remote), "requested")
        restarted = Notifications(self.db)
        self.assertEqual(restarted.draft(pub, remote, mailer), "accepted")
        self.assertEqual(restarted.ready(pub, remote), "requested")
        self.assertEqual(remote.requests, [(number, "Demo")])
        self.assertEqual(len(remote.drafts), 1)
        self.assertEqual(remote.marked, 1)
        mailer.send.assert_called_once()
        message = mailer.send.call_args.args[0]
        self.assertEqual(str(message["To"]), "demo@example.invalid")
        self.assertIn(draft.revision, message.get_content())
        self.assertNotIn(str(self.private), message.get_content())
        self.assertEqual(ask(self.catalog.repo, self.pin, flags, 4).count("Local specification"), 1)

        # Only a synthetic human event can change our disposable main. A
        # rejected PR and a different tree must both leave the new pin absent.
        remote.open = False
        new_pin = root / "next.yaml"
        with patch.dict(os.environ, {"AI_BUDDY_GITHUB_TOKEN": "invented"}, clear=True):
            reader = GitHub(self.public, authorized=True)
        remote.human_merge = reader.human_merge

        def refresh():
            return refresh_catalog(root, branch, final_check, pub, publisher=publisher,
                                   notifications=restarted, destination=new_pin, current=self.pin)

        tree = branch.git("rev-parse", pub.base + "^{tree}").strip()
        wrong_sha = merged_snapshot(remote, root, pub, tree)
        with patch.object(reader, "_api", side_effect=human_evidence(pub, wrong_sha, False)):
            with self.assertRaises(Rejected):
                refresh()
        with patch.object(reader, "_api", side_effect=human_evidence(pub, wrong_sha, True)):
            with self.assertRaisesRegex(CatalogError, "differ"):
                refresh()
        self.assertFalse(new_pin.exists())
        tree = branch.git("rev-parse", pub.revision + "^{tree}").strip()
        merged = merged_snapshot(remote, root, pub, tree)
        with patch.object(reader, "_api", side_effect=human_evidence(pub, merged, True)):
            with patch("ai_buddy.rollout.validate_notes", side_effect=DocumentationError("invalid notes")):
                with self.assertRaisesRegex(CatalogError, "notes"):
                    refresh()
            self.assertFalse(new_pin.exists())
            updated = refresh()
            with self.assertRaises(FileExistsError):
                refresh()
        self.assertEqual(updated.revision, merged)
        with patch("ai_buddy.documentation._render", side_effect=AssertionError("later heading")), \
                patch("ai_buddy.documentation._render_carriers", side_effect=AssertionError("later heading")):
            self.assertEqual(load_catalog(root, new_pin), updated)
        self._installed_commands(root, new_pin, updated)
        with self.assertRaises(CatalogError):
            load_catalog(root, self.pin)
        with self.assertRaises(ValueError):
            read_pending(self.queue, gap.key, updated)
        with self.assertRaises(CatalogError):
            dispatch(root, branch, self.ledger, client=client, catalog_path=new_pin)
        self.assertEqual(len(client.calls), 1)
        previous = set(self.queue.iterdir())
        repeated = ask(root, new_pin, [*flags, "--queue", str(self.queue)], 0)
        self.assertEqual(set(self.queue.iterdir()), previous)
        self.assertIn(merged, repeated)
        self.assertIn(branch.script, repeated)
        self.assertEqual(len(self.ledger.history(gap.key)), 2)
        self.pin, self.catalog = new_pin, updated
        return repeated

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1" and runtime(),
                         "requires isolated checks and AI_BUDDY_TEST_RUNTIME")
    @patch("ai_buddy.github.HTTPSConnection", side_effect=AssertionError("network disabled"))
    def test_carrier_first_then_depth(self, connection):
        original = CATALOG.read_bytes()
        self._exercise("carriers", 19, CarrierRequest("diploid", "exclude"), AGREED,
                       lambda wrong: carrier_patch(wrong=wrong), fake_carrier_notes())
        self.assertNotIn("observed", self.catalog.scripts[PILOT])
        self._exercise("depth", 20, OBSERVED, CHANGE,
                       lambda wrong: sample_patch(self.source, wrong=wrong), fake_reply())
        self.assertIn(CARRIER, self.catalog.scripts)
        self.assertEqual(CATALOG.read_bytes(), original)
        connection.assert_not_called()

    @unittest.skipUnless(os.environ.get("AI_BUDDY_SANDBOX_TEST") == "1" and runtime(),
                         "requires isolated checks and AI_BUDDY_TEST_RUNTIME")
    @patch("ai_buddy.github.HTTPSConnection", side_effect=AssertionError("network disabled"))
    def test_two_reviewed_changes_and_reuse(self, connection):
        original = CATALOG.read_bytes()
        depth = self._exercise("depth", 17, OBSERVED, CHANGE,
                               lambda wrong: sample_patch(self.source, wrong=wrong), fake_reply())
        self.assertEqual(depth.count("denominator=observed"), 2)
        self.assertIn("50.00%", depth)
        self.assertIn("All missing gives NA", depth)
        carriers = self._exercise("carriers", 18, CarrierRequest("diploid", "exclude"), AGREED,
                                  lambda wrong: carrier_patch(wrong=wrong), fake_carrier_notes())
        self.assertIn(CARRIER, carriers)
        self.assertIn(PILOT, self.catalog.scripts)
        self.assertIn("50.00%", ask(self.catalog.repo, self.pin, CHANGE, 0))
        default = ask(self.catalog.repo, self.pin, COMPLETE, 0)
        self.assertIn("33.33%", default)
        self.assertNotIn("denominator=observed", default)
        for policy in ("skip", "zero"):
            unsupported = [policy if word == "NA" else word for word in CHANGE]
            self.assertIn("manual check", ask(self.catalog.repo, self.pin, unsupported, 4))
        self.assertEqual(CATALOG.read_bytes(), original)
        connection.assert_not_called()
