"""Private, independent delivery records for draft email and GitHub review."""

from contextlib import contextmanager
from dataclasses import dataclass
from email.message import EmailMessage
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import ssl

from .github import Rejected
from .publication import Publication, REPOSITORY


def _address(value: str) -> bool:
    return bool(isinstance(value, str) and len(value) <= 254
                and re.fullmatch(r"[a-zA-Z0-9_+%-]+(?:\.[a-zA-Z0-9_+%-]+)*@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", value))


@dataclass(frozen=True, repr=False)
class Reviewer:
    login: str
    email: str

    def __post_init__(self):
        if (not isinstance(self.login, str) or len(self.login) > 39
                or not re.fullmatch(r"[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*", self.login)
                or not _address(self.email)):
            raise ValueError("Check the private reviewer login and email address.")

    @classmethod
    def from_env(cls):
        login = os.environ.get("AI_BUDDY_REVIEWER_LOGIN")
        address = os.environ.get("AI_BUDDY_REVIEWER_EMAIL")
        return cls(login, address) if login and address else None


@dataclass(frozen=True, repr=False)
class SMTPMailer:
    host: str
    sender: str
    username: str
    password: str
    port: int = 465

    @classmethod
    def from_env(cls, *, authorized: bool = False):
        """Use an approved authenticated SMTP server with TLS from connection start."""
        if authorized is not True:
            return None
        values = [os.environ.get("AI_BUDDY_SMTP_" + key) for key in ("HOST", "FROM", "USER", "PASSWORD")]
        if not all(values):
            return None
        port = os.environ.get("AI_BUDDY_SMTP_PORT", "465")
        if (not re.fullmatch(r"[a-zA-Z0-9.-]+", values[0]) or not _address(values[1])
                or not re.fullmatch("[0-9]{1,5}", port) or not 1 <= int(port) <= 65535):
            raise ValueError("Check the approved SMTP host, port and sender.")
        return cls(*values, port=int(port))

    def send(self, message: EmailMessage):
        message["From"] = self.sender
        with smtplib.SMTP_SSL(self.host, self.port, timeout=30, local_hostname="localhost",
                              context=ssl.create_default_context()) as server:
            server.login(self.username, self.password)
            if server.send_message(message, from_addr=self.sender, to_addrs=[str(message["To"])]):
                raise smtplib.SMTPRecipientsRefused({})


def _email(pub: Publication, reviewer: Reviewer) -> EmailMessage:
    message = EmailMessage()
    message["To"] = reviewer.email
    message["Subject"] = f"SNPs_buddy review update for pull request #{pub.number}"
    docs = ("Documentation is included." if pub.documented else
            "Documentation is underway. A separate GitHub review request will follow.")
    message.set_content(
        f"{pub.purpose}\n{pub.url}\n\n"
        f"Tested commit {pub.revision}\n{pub.summary}\n{pub.limitations}\n\n"
        f"{docs}\nThe change is provisional, awaiting human review.\n"
    )
    return message


_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviewers (
    request_id TEXT PRIMARY KEY, repository TEXT NOT NULL, number INTEGER NOT NULL,
    login TEXT NOT NULL, email TEXT NOT NULL, UNIQUE(repository, number)
);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL REFERENCES reviewers(request_id),
    event TEXT NOT NULL, revision TEXT NOT NULL, state TEXT NOT NULL,
    recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS event_history ON deliveries(request_id, event);
"""


class Notifications:
    """One reviewer per request. A restart cannot silently repeat an uncertain send."""

    def __init__(self, path: Path):
        if path.parent.is_symlink() or path.parent.stat().st_mode & 0o077:
            raise ValueError("Use a private local notifications directory with permissions 0700.")
        if not path.is_symlink() and not path.exists():
            path.touch(mode=0o600)
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            raise ValueError("Use a private regular file for notifications.")
        self.path = path
        with self._db() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def _check(pub: Publication):
        if type(pub) is not Publication or pub.repository != REPOSITORY:
            raise ValueError("Require a verified publication.")

    def select(self, pub: Publication, reviewer: Reviewer | None) -> str:
        """Pin the pair once, including across corrections and process restarts."""
        self._check(pub)
        if reviewer is None:
            return "missing_reviewer" if self.status(pub, "email") == "missing_reviewer" else "selected"
        if type(reviewer) is not Reviewer:
            raise ValueError("Provide the approved reviewer pair.")
        with self._db() as db:
            record = (pub.request_id, pub.repository, pub.number, reviewer.login, reviewer.email)
            db.execute("INSERT OR IGNORE INTO reviewers VALUES (?,?,?,?,?)", record)
            saved = db.execute("SELECT * FROM reviewers WHERE request_id=?", (pub.request_id,)).fetchone()
            if saved != record:
                raise ValueError("The request, pull request or selected reviewer conflicts with the private record.")
        return "selected"

    @staticmethod
    def _latest(db, pub, event):
        return db.execute("SELECT id,state,revision FROM deliveries WHERE request_id=? AND event=? "
                          "ORDER BY id DESC LIMIT 1", (pub.request_id, event)).fetchone() or (0, "pending", None)

    def _read(self, pub, event):
        self._check(pub)
        if event not in ("email", "github"):
            raise ValueError("Choose email or github.")
        with self._db() as db:
            pair = db.execute("SELECT login,email FROM reviewers WHERE request_id=? AND repository=? AND number=?",
                              (pub.request_id, pub.repository, pub.number)).fetchone()
            if pair is None:
                return None, 0, "missing_reviewer"
            sequence, state, revision = self._latest(db, pub, event)
            if event == "github" and state in ("ready", "requested", "reviewed") and revision != pub.revision:
                # The request may still be open, but a submitted review only covers its commit.
                state = "superseded"
            return Reviewer(*pair), sequence, state

    def selected_login(self, pub: Publication) -> str:
        """The saved reviewer, independent of later environment changes."""
        reviewer, _, _ = self._read(pub, "github")
        if reviewer is None:
            raise ValueError("No designated reviewer recorded for this publication.")
        return reviewer.login

    def status(self, pub: Publication, event: str) -> str:
        state = self._read(pub, event)[2]
        return "uncertain" if state == "marking" else state

    def live_status(self, pub: Publication, github) -> str:
        """Check the current GitHub review without changing the delivery record or sending."""
        reviewer, _, _ = self._read(pub, "github")
        if reviewer is None:
            return "missing_reviewer"
        if github is None:
            return "unconfigured"

        def blocker():
            current = github.check(pub)
            if current is not True:
                return "stale" if current is False else "unavailable"
            if not pub.documented:
                return "not_ready"
            ready = github.is_ready(pub.number)
            if ready is not True:
                return "not_ready" if ready is False else "unavailable"

        try:
            if reason := blocker():
                return reason
            state = github.review_state(pub.number, reviewer.login, pub.revision)
            # The branch or draft status may have changed during the lookup.
            if reason := blocker():
                return reason
            return state if state in ("absent", "requested", "reviewed") else "unavailable"
        except (OSError, Rejected):
            return "unavailable"

    def _save(self, pub, event, previous, state, *, reconcile=False):
        """Compare and append under one lock. Do not hold a transaction during a network call."""
        with self._db() as db:
            sequence, _, revision = self._latest(db, pub, event)
            if sequence != previous:
                return None
            return db.execute("INSERT INTO deliveries(request_id,event,revision,state) VALUES (?,?,?,?)",
                              (pub.request_id, event, revision if reconcile else pub.revision, state)).lastrowid

    def reconcile(self, pub: Publication, event: str, *, accepted: bool) -> str:
        """Trusted operator only, after checking the service and stopping any sender."""
        _, sequence, state = self._read(pub, event)
        if state not in ("uncertain", "marking") or type(accepted) is not bool:
            raise ValueError("Reconcile only an uncertain action using confirmed service evidence.")
        success = "accepted" if event == "email" else "ready" if state == "marking" else "requested"
        if not self._save(pub, event, sequence, success if accepted else "failed", reconcile=True):
            raise ValueError("Delivery changed during reconciliation. Check its current status.")
        return self.status(pub, event)

    def _send(self, pub, github, event, previous, action, success):
        # A crash at any point after the claim leaves a visible uncertainty.
        sequence, state = previous
        claim = self._save(pub, event, sequence, "marking" if success == "ready" else "uncertain")
        if claim:
            try:
                current = github.check(pub)
            except (OSError, Rejected):
                current = None
            if current is not True:
                self._save(pub, event, claim, state)
                return "unavailable" if current is None else "stale"
            try:
                action()
            except (Rejected, smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused,
                    smtplib.SMTPAuthenticationError, smtplib.SMTPDataError):
                self._save(pub, event, claim, "failed")
            except Exception:
                # A timeout may happen after acceptance. Never store raw errors.
                pass
            else:
                self._save(pub, event, claim, success)
        return self.status(pub, event)

    def draft(self, pub: Publication, github, mailer=None, *, retry: bool = False) -> str:
        """Email the tested revision once. A late retry uses the current documentation status."""
        reviewer, sequence, state = self._read(pub, "email")
        if state != "pending" and not (state == "failed" and retry is True):
            return state
        if github is None or mailer is None:
            return "unconfigured"
        message = _email(pub, reviewer)
        return self._send(pub, github, "email", (sequence, state), lambda: mailer.send(message), "accepted")

    def ready(self, pub: Publication, github, *, retry: bool = False) -> str:
        """Mark a checked, documented PR ready, then request the selected review once."""
        reviewer, sequence, state = self._read(pub, "github")
        if state in ("missing_reviewer", "requested", "reviewed"):
            return state
        if not pub.documented:
            return "not_ready"
        if github is None:
            return "unconfigured"
        try:
            if github.check(pub) is not True:
                return "stale"
            ready = github.is_ready(pub.number)
            if ready is False:
                if state in ("uncertain", "marking") or (state == "failed" and retry is not True):
                    return self.status(pub, "github")
                if state == "ready":
                    return "not_ready"
                result = self._send(pub, github, "github", (sequence, state),
                                    lambda: github.mark_ready(pub.number), "ready")
                if result != "ready":
                    return result
                reviewer, sequence, state = self._read(pub, "github")
                if state in ("requested", "reviewed"):
                    return state
                if github.check(pub) is not True:
                    return "stale"
                ready = github.is_ready(pub.number)
            if ready is not True:
                return "not_ready"
            prior = github.review_state(pub.number, reviewer.login, pub.revision)
            if prior in ("requested", "reviewed"):
                self._save(pub, "github", sequence, prior)
                return self.status(pub, "github")
            if prior != "absent":
                return "unavailable"
            if state == "uncertain" or (state == "failed" and retry is not True):
                return state
        except (OSError, Rejected):
            return "unavailable"
        return self._send(pub, github, "github", (sequence, state),
                          lambda: github.request_review(pub.number, reviewer.login), "requested")
