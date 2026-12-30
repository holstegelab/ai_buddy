"""Private, local Git branches. Stage untrusted diffs in a disposable index."""

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

from .budget import Gap
from .carriers import CarrierRequest
from .catalog import CARRIER, CARRIER_NOTES, Catalog, ENV_FILE, PILOT, snapshot_pack


NOTES = "docs/low_dp_counts.md"
CODE_MESSAGE = "Support observed depths in the whole-file summary"
NOTES_MESSAGE = "Document low-depth assumptions and synthetic checks"
_locks = threading.local()


class BranchError(Exception):
    pass


def _check_patch(patch: str, script: str) -> None:
    """Git ignores some trailing prose. Require each line to belong to one hunk."""
    old_path = "/dev/null" if script == CARRIER else "a/" + script
    header = f"--- {old_path}\n+++ b/{script}\n"
    if (not isinstance(patch, str) or not patch.isascii() or len(patch) > 8192
            or not patch.startswith(header + "@@ ") or not patch.endswith("\n")
            or re.search(r"[^\t\n -~]", patch)):
        raise BranchError("Expected one plain unified diff for the agreed script only.")
    if script == CARRIER and not re.fullmatch(
            r"@@ -0,0 \+1(?:,[1-9][0-9]*)? @@\n(?:\+[^\n]*\n)+", patch[len(header):]):
        raise BranchError("Expected a single new-file hunk.")
    old = new = 0
    for line in patch[len(header):].splitlines():
        if old == new == 0:
            hunk = re.fullmatch(r"@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@(?: .*)?", line)
            if not hunk:
                raise BranchError("Unexpected content outside patch hunks.")
            old, new = map(int, hunk.groups(default="1"))
        elif line and line[0] in " +-":
            old -= line[0] != "+"
            new -= line[0] != "-"
        else:
            raise BranchError("Unexpected content in patch hunk.")
    if old or new:
        raise BranchError("Incomplete patch.")


@dataclass(frozen=True)
class Branch:
    git_dir: Path
    gap: Gap
    request_id: str | None = None

    def __post_init__(self):
        if self.request_id is not None and (not isinstance(self.request_id, str)
                                            or not re.fullmatch("[0-9a-f]{64}", self.request_id)):
            raise BranchError("Unexpected request ID.")

    @property
    def new_file(self):
        return isinstance(self.gap.request, CarrierRequest)

    @property
    def script(self):
        return CARRIER if self.new_file else PILOT

    @property
    def notes(self):
        return CARRIER_NOTES if self.new_file else NOTES

    @property
    def code_title(self):
        return "Count diploid carriers per alternate allele" if self.new_file else CODE_MESSAGE

    @property
    def notes_title(self):
        return "Document carrier counts and synthetic checks" if self.new_file else NOTES_MESSAGE

    @property
    def name(self):
        return "ai-buddy/" + (self.request_id or self.gap.key)[:20]

    @property
    def ref(self):
        return "refs/heads/" + self.name

    @contextmanager
    def writing(self):
        """Serialize writers and publication, including nested calls in this thread."""
        lock = self.git_dir.parent / "write.lock"
        held = getattr(_locks, "held", set())
        key = (os.getpid(), lock.resolve())
        if key in held:
            yield
            return
        with lock.open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            _locks.held = held | {key}
            try:
                yield
            finally:
                _locks.held = held

    def git(self, *args: str, data: str | bytes = "", index: Path | None = None) -> str:
        # Never pass the caller's Git config, identity, agent socket or tokens.
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.git_dir.parent),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
               "GIT_AUTHOR_NAME": "AI Buddy", "GIT_AUTHOR_EMAIL": "buddy@example.invalid",
               "GIT_COMMITTER_NAME": "AI Buddy", "GIT_COMMITTER_EMAIL": "buddy@example.invalid"}
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        git = shutil.which("git")
        if not git:
            raise BranchError("Git unavailable.")
        try:
            return subprocess.run(
                [git, "--no-replace-objects", "--git-dir", str(self.git_dir),
                 "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never",
                 *args],
                env=env, input=data.encode() if isinstance(data, str) else data, capture_output=True,
                timeout=30, check=True,
            ).stdout.decode("utf-8")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise BranchError("Private Git operation failed. Check the base, patch and branch tip.") from exc

    @classmethod
    def create(cls, private: Path, catalog: Catalog, gap: Gap, *, request_id: str | None = None):
        if (private.is_symlink() or not private.is_dir() or private.stat().st_mode & 0o077
                or catalog.revision != gap.revision):
            raise BranchError("Use a private directory and the reviewed main commit.")
        root = Path(tempfile.mkdtemp(prefix="review-", dir=private.resolve()))
        branch = cls(root / "request.git", gap, request_id)
        branch.git("init", "--bare", "--initial-branch=" + branch.name, "--template=", str(branch.git_dir))
        branch.git("index-pack", "--stdin", data=snapshot_pack(catalog))
        (branch.git_dir / "shallow").write_text(gap.revision + "\n", encoding="ascii")
        if branch.new_file and branch.git("ls-tree", gap.revision, "--", branch.script, branch.notes):
            raise BranchError("New script or notes already present at the reviewed base.")
        branch.git("update-ref", branch.ref, gap.revision, "0" * 40)
        return branch

    def tip(self) -> str:
        return self.git("rev-parse", "--verify", self.ref).strip()

    def file(self, revision: str, name: str) -> str:
        if not re.fullmatch("[0-9a-f]{40}", revision) or name not in (self.script, self.notes, ENV_FILE):
            raise BranchError("Unexpected revision or file.")
        return self.git("cat-file", "blob", f"{revision}:{name}")

    def has_notes(self, commit: str) -> bool:
        return bool(self.git("ls-tree", commit, "--", self.notes))

    def _metadata(self, commit: str) -> tuple[str, str]:
        if not re.fullmatch("[0-9a-f]{40}", commit):
            raise BranchError("Expected an exact commit.")
        raw = self.git("cat-file", "commit", commit)
        identity = r"AI Buddy <buddy@example\.invalid> [0-9]+ [+-][0-9]{4}"
        match = re.fullmatch(r"tree [0-9a-f]{40}\nparent ([0-9a-f]{40})\n"
                             f"author {identity}\ncommitter {identity}\n\n([^\n]+)\n", raw)
        if not match:
            raise BranchError("Unexpected outgoing commit identity or headers.")
        return match.groups()

    def notes_current(self, commit: str) -> bool:
        return self.has_notes(commit) and self._metadata(commit)[1] == self.notes_title

    def verify_history(self, commit: str):
        """Allow one clean code change and optionally one documentation commit."""
        base = self.gap.revision
        parent, title = self._metadata(commit)
        code = commit
        if title == self.notes_title:
            if self.git("diff", "--name-status", parent, commit) != f"A\t{self.notes}\n":
                raise BranchError("Unexpected documentation change.")
            code = parent
            parent, title = self._metadata(code)
        if title != self.code_title or parent != base:
            raise BranchError("Unexpected candidate history.")
        changes = self.git("diff", "--name-status", base, code).splitlines()
        # A correction temporarily carries the old notes until re-documentation.
        if code == commit and f"A\t{self.notes}" in changes:
            changes.remove(f"A\t{self.notes}")
        status = "A" if self.new_file else "M"
        if changes != [f"{status}\t{self.script}"]:
            raise BranchError("Unexpected candidate files.")
        entries = self.git("ls-tree", commit, "--", self.script, self.notes).splitlines()
        if any(not entry.startswith("100644 blob ") for entry in entries):
            raise BranchError("Unexpected candidate file mode.")

    def _commit(self, index: Path, parent: str, message: str) -> str:
        tree = self.git("write-tree", index=index).strip()
        return self.git("commit-tree", tree, "-p", parent, "-m", message).strip()

    def _move(self, commit: str, previous: str) -> str:
        # Preserve old tips in the private reflog, outside the outgoing history.
        self.verify_history(commit)
        self.git("update-ref", "--create-reflog", self.ref, commit, previous)
        return commit

    def apply(self, patch: str, parent: str) -> str:
        """Corrections supply a replacement patch relative to the original base."""
        _check_patch(patch, self.script)
        base = self.gap.revision
        with self.writing(), tempfile.TemporaryDirectory(dir=self.git_dir.parent) as tmp:
            if self.tip() != parent:
                raise BranchError("Stale branch.")
            if parent != base:
                self.verify_history(parent)
            index = Path(tmp) / "index"
            self.git("read-tree", base, index=index)
            self.git("apply", "--cached", "--whitespace=error", "-", data=patch, index=index)
            diff = self.git("diff", "--cached", "--name-status", base, index=index)
            status = "A" if self.new_file else "M"
            summary = f" create mode 100644 {self.script}\n" if self.new_file else ""
            if (diff != f"{status}\t{self.script}\n"
                    or self.git("diff", "--cached", "--summary", base, index=index) != summary):
                raise BranchError("Patch contains unexpected files or mode changes.")
            if not self.git("diff", "--cached", "--name-only", parent, "--", self.script, index=index):
                raise BranchError("The patch makes no change.")
            if self.has_notes(parent):
                blob = self.git("rev-parse", parent + ":" + self.notes).strip()
                self.git("update-index", "--add", "--cacheinfo", "100644", blob, self.notes, index=index)
            return self._move(self._commit(index, base, self.code_title), parent)

    def add_notes(self, parent: str, text: str) -> str:
        """Attach validated notes to the exact code the documentation agent saw."""
        if (not isinstance(text, str) or not text.strip() or len(text.encode()) > 16384
                or any(not c.isprintable() and c not in "\t\n" for c in text)):
            raise BranchError("Unexpected documentation text.")
        with self.writing(), tempfile.TemporaryDirectory(dir=self.git_dir.parent) as tmp:
            if self.tip() != parent:
                raise BranchError("Stale documentation.")
            self.verify_history(parent)
            index = Path(tmp) / "index"
            code = parent
            if self.notes_current(parent):
                code = self._metadata(parent)[0]
            elif self.has_notes(parent):
                # Rebuild a code-only parent so superseded notes stay private.
                self.git("read-tree", self.gap.revision, index=index)
                blob = self.git("rev-parse", parent + ":" + self.script).strip()
                self.git("update-index", "--add", "--cacheinfo", "100644", blob, self.script, index=index)
                code = self._commit(index, self.gap.revision, self.code_title)
            self.git("read-tree", code, index=index)
            blob = self.git("hash-object", "-w", "--stdin", data=text).strip()
            self.git("update-index", "--add", "--cacheinfo", "100644", blob, self.notes, index=index)
            return self._move(self._commit(index, code, self.notes_title), parent)
