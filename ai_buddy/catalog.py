"""Read a reviewed Git snapshot without checking out or importing its code."""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha1, sha256
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess

import yaml


DEFAULT_REPO = Path(__file__).resolve().parents[2] / "SNPs_buddy"
CATALOG = Path(__file__).with_suffix(".yaml")
PILOT = "low_dp_counts.smk"
COHORT = "cohort_af_pvalues.py"
CARRIER = "carrier_counts.py"
CARRIER_NOTES = "docs/carrier_counts.md"
ENV_FILE = "envs/snp_buddies.yaml"
CONTRACTS = {PILOT: ("docs/low_dp_counts.md", "observed-depth-v1"),
             CARRIER: (CARRIER_NOTES, "diploid-carriers-v1")}


class CatalogError(Exception):
    """Missing or inconsistent evidence is not evidence of a coding gap."""


class ScriptChanged(CatalogError):
    """One script needs a new review. The others are unaffected."""


@dataclass(frozen=True)
class Catalog:
    repo: Path
    revision: str
    scripts: dict[str, dict]
    # Filled in only when main has moved past the reviewed revision.
    moved: bool = False
    changed: frozenset[str] = frozenset()
    added: tuple[str, ...] = ()


def _objects(repo: Path, *args: str, data: bytes = b"") -> bytes:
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
            input=data, capture_output=True, check=True, timeout=15,
        ).stdout
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise CatalogError("Cannot read the local SNPs_buddy Git snapshot. Check --repo and Git.") from exc


def git_read(repo: Path, *args: str) -> str:
    try:
        return _objects(repo, *args).decode("utf-8")
    except UnicodeError as exc:
        raise CatalogError("Invalid text in the reviewed snapshot.") from exc


def snapshot_pack(catalog: Catalog) -> bytes:
    """Copy one reviewed commit, its trees and blobs. No history or other refs."""
    repo, revision = catalog.repo, catalog.revision
    if git_read(repo, "rev-parse", "--verify", "refs/heads/main").strip() != revision:
        raise CatalogError("The source main changed. Repeat catalog verification.")
    tree = git_read(repo, "rev-parse", "--verify", revision + "^{tree}").strip()
    entries = git_read(repo, "ls-tree", "-r", "-t", revision)
    ids = {revision, tree, *(line.split()[2] for line in entries.splitlines())}
    names = ("\n".join(sorted(ids)) + "\n").encode("ascii")
    return _objects(repo, "pack-objects", "--stdout", "--no-reuse-delta", data=names)


def _metadata(path: Path) -> tuple[str, dict, dict]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        revision, support, scripts = data["revision"], data["support"], data["scripts"]
        if not re.fullmatch("[0-9a-f]{40}", revision) or not isinstance(support, dict):
            raise ValueError
        if not {"README.md", ENV_FILE, "constants.py"} <= support.keys():
            raise ValueError
        fields = ("blob", "task", "support", "interface", "environment", "assumptions", "output", "side_effects")
        if not isinstance(scripts, dict) or not {PILOT, COHORT} <= scripts.keys():
            raise ValueError
        for name, entry in scripts.items():
            if not isinstance(name, str) or not name.isprintable() or not isinstance(entry, dict):
                raise ValueError
            if not all(isinstance(entry[k], str) and entry[k].strip() and entry[k].isprintable()
                       for k in fields):
                raise ValueError
            for key in ("example", "synthetic"):
                if key in entry and (not isinstance(entry[key], str) or not entry[key].isprintable()):
                    raise ValueError
        if scripts[COHORT]["task"] != "cohort_af" or support.keys() & scripts.keys():
            raise ValueError
        # The command builder and pilot example only cover this reviewed contract.
        if scripts[PILOT]["task"] != "low_depth" or scripts[PILOT]["match"] != {
            "threshold": 10, "comparison": "<", "missing": "ignore",
            "denominator": "all", "scope": "whole",
        }:
            raise ValueError
        if "observed" in scripts[PILOT]:
            if scripts[PILOT]["observed"] != {"empty": "NA"} or "docs/low_dp_counts.md" not in support:
                raise ValueError
        if CARRIER in scripts:
            from .carriers import MATCH
            if (scripts[CARRIER]["task"] != "carriers" or scripts[CARRIER].get("match") != MATCH
                    or CARRIER_NOTES not in support):
                raise ValueError
        return revision, support, scripts
    except (OSError, KeyError, TypeError, ValueError, RecursionError, yaml.YAMLError) as exc:
        raise CatalogError("Catalog metadata unavailable or invalid. Review catalog.yaml.") from exc


@lru_cache(maxsize=8)
def _inventory(repo: Path, revision: str):
    """Cache only the immutable path list. Recheck refs and every object on each lookup."""
    files, trees = {}, []
    for line in git_read(repo, "ls-tree", "-r", "-t", revision).splitlines():
        details, name = line.split("\t", 1)
        mode, kind, oid = details.split()
        if kind == "tree" and mode == "040000":
            trees.append(oid)
        elif kind == "blob" and mode in {"100644", "100755"}:
            files[name] = oid
        else:
            raise CatalogError("Unreviewed file type in snapshot.")
    return files, tuple(trees)


def _check_sources(repo: Path, revision: str, expected: dict[str, str], trees: tuple[str, ...]):
    """One batch validates the commit, all trees and the actual file bytes."""
    root = revision + "^{tree}"
    objects = [(revision, "commit"), (root, "tree")]
    objects.extend((oid, "tree") for oid in trees)
    objects.extend((oid, "blob") for oid in expected.values())
    ids = "".join(oid + "\n" for oid, _ in objects).encode("ascii")
    stream = BytesIO(_objects(repo, "cat-file", "--batch", data=ids))
    digests = {}
    root_id = b""
    for oid, kind in objects:
        header = stream.readline().split()
        expected_id = root_id if oid == root else oid.encode()
        if len(header) != 3 or header[:2] != [expected_id, kind.encode()] or not header[2].isdigit():
            raise CatalogError("Incomplete catalog. A required Git object is missing.")
        data = stream.read(int(header[2]))
        actual = sha1(f"{kind} {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
        if actual.encode() != expected_id or stream.read(1) != b"\n" or not data.strip():
            raise CatalogError("Incomplete catalog. A required Git object is empty or corrupt.")
        if kind == "commit":
            root_id = data.partition(b"\n")[0].removeprefix(b"tree ")
        if kind == "blob":
            digests[oid] = sha256(data).hexdigest()
    return digests


def _tree(repo: Path, revision: str) -> dict[str, str]:
    lines = git_read(repo, "ls-tree", "-r", revision).strip("\n").split("\n")
    return {name: details.split()[2] for details, name in (line.split("\t", 1) for line in lines if line)}


def _moved(repo: Path, tips: set[str], expected: dict[str, str], scripts: dict) -> tuple[frozenset, tuple]:
    """Find reviewed scripts affected by newer commits, and files nobody has reviewed."""
    trees = [_tree(repo, tip) for tip in tips]
    changed = set()
    for script in scripts:
        # Manual entries may import any support file. A README edit affects none of them.
        needs = {PILOT: [ENV_FILE], CARRIER: [ENV_FILE], COHORT: []}.get(script, [ENV_FILE, "constants.py"])
        if any(tree.get(name) != expected[name] for tree in trees for name in (script, *needs)):
            changed.add(script)
    return frozenset(changed), tuple(sorted({name for tree in trees for name in tree} - expected.keys()))


def load_catalog(repo: Path = DEFAULT_REPO, path: Path = CATALOG, *, allow_moved: bool = False) -> Catalog:
    """Verify the pinned revision.

    By default a newer main stops everything, because a coding request or publication must
    start from it. Displaying a pinned command only needs that script to be unchanged.
    """
    revision, support, scripts = _metadata(path)
    repo = repo.absolute()
    refs = git_read(repo, "for-each-ref", "--format=%(refname) %(objectname)",
                    "refs/heads/main", "refs/remotes/origin/main")
    tips = dict(line.split(" ", 1) for line in refs.splitlines())
    if "refs/heads/main" not in tips:
        raise CatalogError("Catalog unavailable. No local main branch.")
    newer = set(tips.values()) - {revision}
    if newer and not allow_moved:
        raise CatalogError("Stale catalog. Compare local main and origin/main with the reviewed pin "
                           f"{revision} before recommending scripts.")
    observed, trees = _inventory(repo, revision)
    expected = {**support, **{name: entry["blob"] for name, entry in scripts.items()}}
    if observed != expected:
        raise CatalogError("Stale catalog. The reviewed file list or blob IDs differ from main.")
    digests = _check_sources(repo, revision, expected, trees)
    # Promotion validates the full example. Later changes to the Markdown
    # renderer must not change the meaning of an already reviewed pin.
    for script, (notes, version) in CONTRACTS.items():
        if script not in scripts or script == PILOT and "observed" not in scripts[PILOT]:
            continue
        binding = {"contract": version, "source_sha256": digests[expected[script]], "notes_blob": expected[notes]}
        if scripts[script].get("reviewed_notes") != binding:
            raise CatalogError("Recheck the reviewed source, notes and contract version before using this pin.")
    if newer:
        return Catalog(repo, revision, scripts, True, *_moved(repo, newer, expected, scripts))
    return Catalog(repo, revision, scripts)
