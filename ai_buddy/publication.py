"""Publish only the checked candidate. The reviewer owns the merge."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from .branch import Branch
from .carriers import commands as carrier_commands
from .catalog import CATALOG, load_catalog
from .pilot import commands
from .review import Review, ReviewError


REPOSITORY = "holstegelab/SNPs_buddy"
URL = f"https://github.com/{REPOSITORY}"
SHA = r"[0-9a-f]{40}"
TITLES = {"low-depth": "Add an observed-depth denominator to low_dp_counts.smk",
          "carriers": "Count carriers per alternate allele"}
BODY = ("Independent isolated checks passed on synthetic VCF records. "
        "Please review the biological assumptions, usage and tests before merging.")


class PublicationError(Exception):
    """Stop here, preserving the previous release and the private candidate."""


@dataclass(frozen=True)
class Publication:
    request_id: str
    branch: str
    revision: str
    base: str
    number: int
    documented: bool
    previous: str | None = None
    task: str = "low-depth"
    earlier: tuple[str, ...] = ()

    def __post_init__(self):
        # Receipts written before revision tracking only carry 'previous'.
        if type(self.earlier) is list:
            object.__setattr__(self, "earlier", tuple(self.earlier))
        if (not re.fullmatch(r"[0-9a-f]{64}", self.request_id)
                or self.branch != "ai-buddy/" + self.request_id[:20]
                or any(not re.fullmatch(SHA, sha) for sha in (self.base, self.revision))
                or self.revision == self.base
                or type(self.earlier) is not tuple or self.earlier and self.previous is None
                or any(type(sha) is not str or not re.fullmatch(SHA, sha) for sha in self.superseded)
                or self.revision in self.superseded or len(set(self.superseded)) != len(self.superseded)
                or type(self.number) is not int or self.number < 1
                or type(self.documented) is not bool or self.task not in ("low-depth", "carriers")):
            raise PublicationError("Invalid publication record.")

    @property
    def superseded(self) -> tuple[str, ...]:
        """Previously published commits, newest first. Exclude private drafts."""
        return () if self.previous is None else (self.previous, *self.earlier)

    @property
    def repository(self):
        return REPOSITORY

    @property
    def url(self):
        return f"{URL}/pull/{self.number}"

    @property
    def purpose(self):
        if self.task == "carriers":
            return "Count diploid carriers per alternate allele in each VCF record"
        return "Add an optional observed-depth denominator to low_dp_counts.smk"

    @property
    def summary(self):
        if self.task == "carriers":
            return ("Isolated synthetic check passed. Genotypes 0/1, 1/1, 1/2 and ./. "
                    "gave three carriers of allele 1 and one of allele 2.")
        return ("Isolated dry runs and synthetic checks passed. Depths 8, 10 and missing "
                "gave 33.33% by default and 50.00% with observed depths. "
                "All missing gave NA in observed mode. Repeated positions kept separate rows.")

    @property
    def limitations(self):
        if self.task == "carriers":
            return ("Use diploid GT calls from a plain VCF. Missing and partial calls are excluded. "
                    "No quality filters are applied.")
        return ("Whole VCF only. Count FORMAT/DP < 10 reads regardless of GT. "
                "Missing depths never count as low. Exclude them from the observed denominator. "
                "Avoid region mode and use a fresh working directory.")


def _check(branch: Branch, report: Review, *, publishing: bool):
    if type(report) is not Review or type(branch) is not Branch:
        raise ReviewError("Provide the original independent review and branch.")
    report.require_current(branch, publication=publishing)
    if publishing and branch.has_notes(report.commit):
        from .documentation import validate_notes
        validate_notes(branch.file(report.commit, branch.notes), report.digest, script=branch.script)


def attach_notes(branch: Branch, report: Review, notes) -> str:
    """A local branch update only. The new commit needs its own real review."""
    from .documentation import Notes, validate_notes

    with branch.writing():
        _check(branch, report, publishing=False)
        if type(notes) is not Notes or notes.commit != report.commit:
            raise PublicationError("Documentation was prepared for different code.")
        validate_notes(notes.text, report.digest, script=branch.script)
        return branch.add_notes(notes.commit, notes.text)


@contextmanager
def _export(branch: Branch, revision: str):
    """Export a new, shallow bare repository with only reachable, reviewed objects."""
    base = branch.gap.revision
    branch.verify_history(revision)
    history = branch.git("rev-list", revision).splitlines()
    if history[-1:] != [base] or len(history) not in (2, 3):
        raise PublicationError("Unexpected outgoing history.")
    with tempfile.TemporaryDirectory(dir=branch.git_dir.parent) as tmp:
        clean = Branch(Path(tmp) / "publish.git", branch.gap, branch.request_id)
        clean.git("init", "--bare", "--template=", "--initial-branch=" + branch.name,
                  str(clean.git_dir))
        # Never pass the original Git directory, its configuration, private
        # reflogs, dangling objects or local review records to the transport.
        objects = branch.git("rev-list", "--objects", "--no-object-names", revision)
        prefix = clean.git_dir / "objects" / "pack" / "pack"
        branch.git("pack-objects", "--no-reuse-delta", "--no-reuse-object", str(prefix),
                   data=objects)
        (clean.git_dir / "shallow").write_text(base + "\n", encoding="ascii")
        clean.git("update-ref", clean.ref, revision, "0" * 40)
        clean.verify_history(revision)
        if clean.git("rev-list", "--objects", "--no-object-names", revision) != objects:
            raise PublicationError("Could not verify the clean export.")
        yield clean.git_dir


def _with_history(pub: Publication, old: Publication | None) -> Publication:
    # A retry keeps the original history. A restored revision is current again.
    if old is None:
        return pub
    if (pub.request_id, pub.number, pub.task) != (old.request_id, old.number, old.task):
        raise PublicationError("Previous receipt belongs to a different publication.")
    prior = tuple(sha for sha in (old.revision, *old.superseded) if sha != pub.revision)
    return replace(pub, previous=prior[0] if prior else None, earlier=prior[1:])


def _instructions(pub: Publication, vcf: str | None) -> str:
    lines = [
        "provisional, awaiting human review",
        f"{pub.branch} at {pub.revision}",
        pub.url, pub.summary, pub.limitations,
    ]
    if pub.superseded:
        lines.extend(f"Supersedes {sha}." for sha in pub.superseded)
        lines.append("If you used an earlier revision, switch to the new revision and repeat any affected checks.")
    lines.extend([
        "Start in a writable parent directory and stay in the same Bash shell.",
        "Fetch just the tested Git revision. Stop on any error or a different commit.",
        'candidate=$(mktemp -d ./candidate.XXXXXXXX) &&',
        'cd -- "$candidate" &&',
        "git init --bare --template= candidate.git &&",
        f"git --git-dir candidate.git fetch --no-tags --depth=1 {URL}.git {pub.revision} &&",
        f'test "$(git --git-dir candidate.git rev-parse --verify FETCH_HEAD)" = {pub.revision}',
        "",
        (carrier_commands(Path("candidate.git"), pub.revision, vcf) if pub.task == "carriers" else
         commands(Path("."), pub.revision, vcf, git_dir=Path("candidate.git"), observed=True)),
    ])
    return "\n".join(lines)


class Publisher:
    """Serialize release and documentation on one branch. No merge or approval API."""

    def __init__(self, directory: Path, github, *, catalog_path: Path = CATALOG):
        if directory.is_symlink() or not directory.is_dir() or directory.stat().st_mode & 0o077:
            raise PublicationError("Use a private local publication directory with permissions 0700.")
        if github is None:
            raise PublicationError("No authorized GitHub service. Keep the candidate private.")
        if getattr(github, "directory", directory) != directory:
            raise PublicationError("Use the same private publication directory for GitHub.")
        self.directory = directory
        self.github = github
        self.catalog_path = catalog_path

    def _read(self, key: str) -> Publication | None:
        if type(key) is not str or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise PublicationError("Invalid publication request ID.")
        record = self.directory / (key + ".json")
        if record.is_symlink():
            raise PublicationError("Invalid publication record.")
        if not record.exists():
            return None
        try:
            pub = Publication(**json.loads(record.read_text(encoding="utf-8")))
        except (OSError, TypeError, ValueError, RecursionError):
            raise PublicationError("Cannot verify the last publication.") from None
        if pub.request_id != key:
            raise PublicationError("Publication record belongs to a different request.")
        return pub

    def receipt(self, request_id: str) -> Publication | None:
        """Read the latest private receipt without republishing or contacting GitHub."""
        return self._read(request_id)

    def _write(self, pub: Publication):
        with tempfile.NamedTemporaryFile("w", dir=self.directory, delete=False, encoding="utf-8") as file:
            json.dump(asdict(pub), file, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        os.replace(file.name, self.directory / (pub.request_id + ".json"))

    def _main(self, repo: Path, base: str):
        if load_catalog(repo, self.catalog_path).revision != base or self.github.head("main") != base:
            raise PublicationError("Upstream main changed. Repeat lookup and review on the new base.")

    def publish(self, repo: Path, branch: Branch, report: Review) -> Publication:
        """One checked push and one draft at most. A retry reconciles both first."""
        key = branch.request_id or branch.gap.key
        with branch.writing(), (self.directory / (key + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            _check(branch, report, publishing=True)
            base, revision = branch.gap.revision, report.commit
            named = branch.name
            task = branch.gap.spec()["task"]
            documented = branch.notes_current(revision)
            old = self._read(key)
            self._main(repo, base)
            remote = self.github.head(named)
            pr = self.github.find(named)
            if old and (pr is None or pr.number != old.number or old.task != task):
                raise PublicationError("The recorded pull request changed or is missing.")
            if pr and (not pr.open or pr.revision != remote or not pr.draft and not documented):
                raise PublicationError("The pull request is closed, out of date or already ready.")
            if remote != revision:
                if remote != (old.revision if old else None):
                    raise PublicationError("Unexpected remote branch. Inspect it before publishing.")
                with _export(branch, revision) as clean:
                    _check(branch, report, publishing=True)
                    self._main(repo, base)
                    self.github.push(clean, named, revision, expected=remote)
                if self.github.head(named) != revision:
                    raise PublicationError("Push unconfirmed. Verify the branch before retrying.")
            self._main(repo, base)
            _check(branch, report, publishing=True)
            if pr is None:
                pr = self.github.open_draft(named, TITLES[task], BODY)
                if not pr.open or not pr.draft or pr.revision != revision:
                    raise PublicationError("Could not confirm the new draft pull request.")
            pub = Publication(key, named, revision, base, pr.number, documented, task=task)
            pub = _with_history(pub, old)
            if self.github.confirm(pub) is not True:
                raise PublicationError("Pull request no longer matches the checked revision.")
            self._write(pub)
            return pub

    def instructions(self, pub: Publication, branch: Branch, report: Review, *,
                     vcf: str | None = None) -> str:
        """Check the live revision before offering display-only user commands."""
        with branch.writing():
            _check(branch, report, publishing=True)
            if (self._read(report.request_id) != pub or pub.revision != report.commit
                    or pub.base != branch.gap.revision or not self.github.check(pub)):
                raise PublicationError("Stale provisional revision. Obtain the current review.")
            return _instructions(pub, vcf)
