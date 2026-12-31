"""Where the SNPs_buddy scripts are. Their Git history is only read, and nothing is checked out or changed."""

from hashlib import sha1
import os
from pathlib import Path
import re
import shutil
import subprocess


def _default_repo() -> Path:
    """The folder next to ai_buddy, also if the clone has the name in small letters."""
    parent = Path(__file__).resolve().parents[2]
    names = ("SNPs_buddy", "snps_buddy", "snp_buddy")
    return next((parent / name for name in names if (parent / name).is_dir()), parent / names[0])


DEFAULT_REPO = _default_repo()
PILOT = "low_dp_counts.smk"
COHORT = "cohort_af_pvalues.py"
CARRIER = "carrier_counts.py"
# The settings that the guided questions fill in. Without them the script is read like any other.
NEEDS = {PILOT: ("vcf", "min_dp"),
         COHORT: ("vcf", "cohort", "output", "sample_column", "has_header", "min_dp")}


class CatalogError(Exception):
    """A folder that cannot be read is not evidence that a script does not exist."""


def git_read(repo: Path, *args: str) -> str:
    """Only read Git objects and refs, never the checkout, hooks or remote."""
    executable = shutil.which("git")
    if not executable:
        raise CatalogError("Git unavailable. Activate the ai_buddy environment.")
    try:
        return subprocess.run(
            [executable, "--no-replace-objects", "--git-dir", str(repo / ".git"),
             "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never", *args],
            env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_OPTIONAL_LOCKS": "0",
                 "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"},
            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=15,
        ).stdout.decode("utf-8")
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise CatalogError("Cannot read the local SNPs_buddy Git folder. Check --repo and Git.") from exc


def remote_main(url: str) -> str:
    """The newest commit on a public main branch, or nothing without a connection."""
    try:
        reply = subprocess.run(
            [shutil.which("git") or "git", "-c", "credential.helper=", "ls-remote", url, "refs/heads/main"],
            env={**{key: value for key, value in os.environ.items() if key.lower() in ("https_proxy", "ssl_cert_file")},
                 "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                 "GIT_TERMINAL_PROMPT": "0"},
            cwd="/", stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True).stdout.decode("ascii")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ""
    return match[0] if (match := re.match(r"[0-9a-f]{40}\b", reply)) else ""


def version(repo: Path, name: str) -> str:
    """The commit of the folder, and whether this file still equals it."""
    try:
        commit = git_read(repo, "rev-parse", "HEAD").strip()
        data = (repo / name).read_bytes()
        same = git_read(repo, "rev-parse", f"HEAD:{name}").strip() == sha1(
            f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
    except (CatalogError, OSError):
        return "not in Git"
    return commit if same else f"{commit}, with changes that are not in Git yet"
