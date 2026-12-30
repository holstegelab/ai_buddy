"""Private, invented reviewer settings. No live mail or GitHub calls."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import smtplib
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ai_buddy.github import Rejected
from ai_buddy.notifications import Notifications, Reviewer, SMTPMailer
from ai_buddy.publication import Publication


DRAFT = Publication("a" * 64, "ai-buddy/" + "a" * 20, "b" * 40, "c" * 40, 13, False)
FINAL = replace(DRAFT, revision="d" * 40, documented=True, previous=DRAFT.revision)
CONTACT = Reviewer("example-reviewer", "reviewer@example.invalid")


class FakeGitHub:
    def __init__(self):
        self.current = True
        self.ready = False
        self.prior = "absent"
        self.marks = []
        self.requests = []

    def check(self, pub):
        return self.current

    def is_ready(self, number):
        return self.ready

    def mark_ready(self, number):
        self.marks.append(number)
        self.ready = True

    def review_state(self, number, login, revision):
        return self.prior

    def request_review(self, number, login):
        self.requests.append((number, login))
        self.prior = "requested"


class NotificationTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "notices.sqlite"
        self.log = Notifications(self.path)
        self.github = FakeGitHub()
        self.mailer = Mock()

    def select(self):
        self.assertEqual(self.log.select(DRAFT, CONTACT), "selected")

    def test_one_of_each_across_restarts(self):
        self.select()
        self.assertEqual(self.log.ready(DRAFT, self.github), "not_ready")
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "accepted")
        message, = self.mailer.send.call_args.args
        self.assertEqual(str(message["To"]), CONTACT.email)
        for expected in (DRAFT.url, DRAFT.revision, DRAFT.summary, DRAFT.purpose, DRAFT.limitations,
                         "Documentation is underway"):
            self.assertIn(expected, message.get_content())
        for excluded in (CONTACT.login, DRAFT.request_id, str(self.path)):
            self.assertNotIn(excluded, message.as_string())
        reopened = Notifications(self.path)
        self.assertEqual(reopened.select(FINAL, None), "selected")
        self.assertEqual(reopened.ready(FINAL, self.github), "requested")
        # No channel should need another service call for a completed event.
        self.assertEqual(Notifications(self.path).draft(FINAL, None, None, retry=True), "accepted")
        self.assertEqual(Notifications(self.path).ready(FINAL, None, retry=True), "requested")
        self.assertEqual(self.github.marks, [FINAL.number])
        self.assertEqual(self.github.requests, [(FINAL.number, CONTACT.login)])
        self.mailer.send.assert_called_once()
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        self.assertNotIn(DRAFT.summary.encode(), self.path.read_bytes())

    def test_missing_conflicting_and_unavailable_settings(self):
        self.assertEqual(self.log.select(DRAFT, None), "missing_reviewer")
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "missing_reviewer")
        self.assertEqual(self.log.ready(FINAL, self.github), "missing_reviewer")
        self.select()
        self.assertEqual(self.log.draft(DRAFT, self.github), "unconfigured")
        self.assertEqual(self.log.ready(FINAL, None), "unconfigured")
        with self.assertRaises(ValueError):
            self.log.select(DRAFT, replace(CONTACT, email="other@example.invalid"))
        with self.assertRaises(ValueError):
            self.log.select(replace(FINAL, number=14), CONTACT)
        with self.assertRaises(ValueError):
            self.log.select(replace(DRAFT, request_id="f" * 64, branch="ai-buddy/" + "f" * 20), CONTACT)
        self.github.current = False
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "stale")
        self.assertEqual(self.log.ready(FINAL, self.github), "stale")
        self.github.check = Mock(side_effect=TimeoutError())
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "unavailable")
        self.assertEqual(self.log.ready(FINAL, self.github), "unavailable")
        self.mailer.send.assert_not_called()
        self.assertFalse(self.github.marks + self.github.requests)

    def test_replay_keeps_history_and_live_status_reports_staleness_without_resending(self):
        self.select()
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "accepted")
        self.assertEqual(self.log.ready(FINAL, self.github), "requested")
        reopened = Notifications(self.path)
        before = self.path.read_bytes()
        self.github.current = False
        self.assertEqual(reopened.ready(FINAL, self.github, retry=True), "requested")
        self.assertEqual(reopened.live_status(FINAL, self.github), "stale")
        self.github.current = True
        for state in ("requested", "reviewed", "absent"):
            self.github.prior = state
            self.assertEqual(reopened.live_status(FINAL, self.github), state)
            self.assertEqual(reopened.status(FINAL, "github"), "requested")
        self.github.check = Mock(side_effect=[True, False])
        self.assertEqual(reopened.live_status(FINAL, self.github), "stale")
        self.github.check = Mock(return_value=True)
        self.github.is_ready = Mock(side_effect=[True, False])
        self.assertEqual(reopened.live_status(FINAL, self.github), "not_ready")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.github.marks, [FINAL.number])
        self.assertEqual(self.github.requests, [(FINAL.number, CONTACT.login)])
        self.mailer.send.assert_called_once()

    def test_live_status_never_marks_a_draft_ready_or_requests_review(self):
        self.assertEqual(self.log.live_status(FINAL, self.github), "missing_reviewer")
        self.select()
        self.assertEqual(self.log.live_status(FINAL, None), "unconfigured")
        self.assertEqual(self.log.live_status(DRAFT, self.github), "not_ready")
        self.assertEqual(self.log.live_status(FINAL, self.github), "not_ready")
        self.github.ready = True
        self.assertEqual(self.log.live_status(FINAL, self.github), "absent")
        self.github.review_state = Mock(side_effect=TimeoutError("private diagnostic"))
        self.assertEqual(self.log.live_status(FINAL, self.github), "unavailable")
        self.github.review_state.assert_called_once_with(FINAL.number, CONTACT.login, FINAL.revision)
        self.assertEqual(self.log.status(FINAL, "github"), "pending")
        self.assertFalse(self.github.marks + self.github.requests)

    def test_existing_request_or_review(self):
        for number, prior in enumerate(("requested", "reviewed"), 1):
            letter = str(number)
            pub = replace(FINAL, number=number, request_id=letter * 64, branch="ai-buddy/" + letter * 20)
            self.log.select(pub, CONTACT)
            self.github.review_state = Mock(return_value=prior)
            self.assertEqual(self.log.ready(pub, self.github), prior)
            self.github.review_state.assert_called_once_with(number, CONTACT.login, FINAL.revision)
            self.assertEqual(self.log.status(pub, "github"), prior)
        self.assertFalse(self.github.requests)

    def test_stale_after_ready_never_requests_review(self):
        self.select()
        self.github.check = Mock(side_effect=[True, True, False])
        self.assertEqual(self.log.ready(FINAL, self.github), "stale")
        self.assertEqual(self.github.marks, [FINAL.number])
        self.assertFalse(self.github.requests)

    def test_receipt_rechecked_before_each_action(self):
        self.select()
        self.github.check = Mock(side_effect=lambda pub: pub == DRAFT)
        fabricated = replace(DRAFT, documented=True)
        self.assertEqual(self.log.draft(fabricated, self.github, self.mailer), "stale")
        self.assertEqual(self.log.ready(fabricated, self.github), "stale")
        self.mailer.send.assert_not_called()
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "accepted")
        self.github.check = Mock(side_effect=[True, False])
        self.assertEqual(self.log.ready(FINAL, self.github), "stale")
        self.assertFalse(self.github.marks)
        self.github.ready = True
        self.github.check = Mock(side_effect=[True, False])
        self.assertEqual(self.log.ready(FINAL, self.github), "stale")
        self.assertFalse(self.github.requests)
        self.assertEqual(self.log.status(FINAL, "github"), "pending")

    def test_corrected_commit_rechecks_prior_reviews(self):
        self.select()
        self.github.prior = "reviewed"
        self.assertEqual(self.log.ready(FINAL, self.github), "reviewed")
        corrected = replace(FINAL, revision="e" * 40, previous=FINAL.revision)
        self.assertEqual(self.log.status(corrected, "github"), "superseded")
        self.github.prior = "absent"
        self.assertEqual(self.log.ready(corrected, self.github), "requested")
        updated = replace(FINAL, revision="f" * 40, previous=corrected.revision, earlier=(FINAL.revision,))
        reopened = Notifications(self.path)
        self.assertEqual(reopened.ready(updated, self.github), "requested")
        self.assertEqual(reopened.live_status(updated, self.github), "requested")
        self.assertEqual(self.github.requests, [(FINAL.number, CONTACT.login)])

    def test_reconciled_result_keeps_original_commit(self):
        self.select()
        self.github.request_review = Mock(side_effect=TimeoutError())
        self.assertEqual(self.log.ready(FINAL, self.github), "uncertain")
        updated = replace(FINAL, revision="f" * 40, previous=FINAL.revision)
        self.assertEqual(self.log.reconcile(updated, "github", accepted=True), "superseded")
        self.assertEqual(self.log.status(FINAL, "github"), "requested")

    def test_timeout_after_email_does_not_repeat_or_block_github(self):
        self.select()
        self.mailer.send.side_effect = TimeoutError("private diagnostic")
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "uncertain")
        self.log = Notifications(self.path)
        self.assertEqual(self.log.ready(FINAL, self.github), "requested")
        self.assertEqual(self.log.draft(FINAL, self.github, self.mailer, retry=True), "uncertain")
        self.assertEqual(self.log.reconcile(FINAL, "email", accepted=True), "accepted")
        self.assertEqual(self.log.draft(FINAL, self.github, self.mailer), "accepted")
        self.mailer.send.assert_called_once()
        self.assertNotIn(b"private diagnostic", self.path.read_bytes())
        with self.assertRaises(ValueError):
            self.log.reconcile(DRAFT, "email", accepted=False)

    def test_confirmed_email_failure_can_retry_only_explicitly(self):
        self.select()
        self.mailer.send.side_effect = [smtplib.SMTPRecipientsRefused({}), None]
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "failed")
        self.assertEqual(self.log.ready(FINAL, self.github), "requested")
        self.assertEqual(self.log.draft(FINAL, self.github, self.mailer), "failed")
        self.assertEqual(self.log.draft(FINAL, self.github, self.mailer, retry=True), "accepted")
        self.assertEqual(self.mailer.send.call_count, 2)
        self.assertIn("Documentation is included.", self.mailer.send.call_args.args[0].get_content())

    def test_github_failure_does_not_block_email(self):
        self.select()
        self.github.request_review = Mock(side_effect=[Rejected("refused"), None])
        self.assertEqual(self.log.ready(FINAL, self.github), "failed")
        self.assertEqual(self.log.draft(FINAL, self.github, self.mailer), "accepted")
        self.assertEqual(self.log.ready(FINAL, self.github), "failed")
        self.assertEqual(self.log.ready(FINAL, self.github, retry=True), "requested")
        self.assertEqual(self.github.request_review.call_count, 2)
        self.assertEqual(self.github.marks, [FINAL.number])

    def test_request_timeout_reconciles_using_existing_review(self):
        self.select()
        self.github.request_review = Mock(side_effect=OSError("private diagnostic"))
        self.assertEqual(self.log.ready(FINAL, self.github), "uncertain")
        self.log = Notifications(self.path)
        self.assertEqual(self.log.ready(FINAL, self.github, retry=True), "uncertain")
        self.github.prior = "reviewed"
        self.assertEqual(self.log.ready(FINAL, self.github), "reviewed")
        self.github.request_review.assert_called_once()

    def test_ready_timeout_checks_actual_state_before_continuing(self):
        self.select()
        self.github.mark_ready = Mock(side_effect=TimeoutError())
        self.assertEqual(self.log.ready(FINAL, self.github), "uncertain")
        self.assertEqual(self.log.ready(FINAL, self.github, retry=True), "uncertain")
        self.assertFalse(self.github.requests)
        self.github.ready = True
        self.assertEqual(Notifications(self.path).ready(FINAL, self.github), "requested")
        self.github.mark_ready.assert_called_once()
        self.assertEqual(self.github.requests, [(FINAL.number, CONTACT.login)])

    def test_concurrent_attempts_do_not_duplicate_either_action(self):
        self.select()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.log.draft(DRAFT, self.github, self.mailer), range(8)))
            list(pool.map(lambda _: self.log.ready(FINAL, self.github), range(8)))
        self.mailer.send.assert_called_once()
        self.assertEqual(self.github.marks, [FINAL.number])
        self.assertEqual(self.github.requests, [(FINAL.number, CONTACT.login)])
        self.assertEqual(self.log.status(FINAL, "github"), "requested")

    def test_process_interruption_is_held_even_if_restarted(self):
        self.select()
        self.mailer.send.side_effect = [KeyboardInterrupt(), None]
        with self.assertRaises(KeyboardInterrupt):
            self.log.draft(DRAFT, self.github, self.mailer)
        self.log = Notifications(self.path)
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer), "uncertain")
        self.assertEqual(self.log.reconcile(DRAFT, "email", accepted=False), "failed")
        self.assertEqual(self.log.draft(DRAFT, self.github, self.mailer, retry=True), "accepted")

    def test_private_configuration_and_journal(self):
        for login, address in (("bad/login", CONTACT.email), (CONTACT.login, "x@example.invalid\nCc: user"),
                               (CONTACT.login, "one@example.invalid,two@example.invalid")):
            with self.assertRaises(ValueError):
                Reviewer(login, address)
        link = self.path.parent / "link"
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            Notifications(link)
        shared = self.path.parent / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        with self.assertRaises(ValueError):
            Notifications(shared / "log")

    @patch("ai_buddy.notifications.smtplib.SMTP_SSL")
    def test_opt_in_transport_only_with_complete_settings(self, connection):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(Reviewer.from_env())
            self.assertIsNone(SMTPMailer.from_env(authorized=True))
            os.environ.update(AI_BUDDY_REVIEWER_LOGIN=CONTACT.login, AI_BUDDY_REVIEWER_EMAIL=CONTACT.email,
                              AI_BUDDY_SMTP_HOST="mail.example.invalid", AI_BUDDY_SMTP_FROM="bot@example.invalid",
                              AI_BUDDY_SMTP_USER="testbot", AI_BUDDY_SMTP_PASSWORD="invented-password")
            self.assertIsNone(SMTPMailer.from_env())
            self.assertEqual(Reviewer.from_env(), CONTACT)
            mailer = SMTPMailer.from_env(authorized=True)
            self.assertNotIn("invented-password", repr(mailer))
            connection.assert_not_called()
            self.select()
            server = connection.return_value.__enter__.return_value
            server.send_message.return_value = {}
            self.assertEqual(self.log.draft(DRAFT, self.github, mailer), "accepted")
            server.login.assert_called_once_with("testbot", "invented-password")
            server.send_message.assert_called_once()
            self.assertEqual(server.send_message.call_args.kwargs["to_addrs"], [CONTACT.email])
            self.assertNotIn(b"invented-password", self.path.read_bytes())
