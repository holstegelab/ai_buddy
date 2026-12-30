"""Verify a completed human merge and stage a new catalog without changing the shipped pin."""

from pathlib import Path
import re
import tempfile

import yaml

from .branch import Branch
from .carriers import MATCH
from .catalog import CATALOG, CARRIER, CONTRACTS, PILOT, Catalog, CatalogError, _metadata, git_read, load_catalog
from .documentation import DocumentationError, validate_notes
from .notifications import Notifications
from .publication import Publication, Publisher, PublicationError, SHA, _check
from .review import Review


def _entry(branch: Branch, commit: str, scripts: dict):
    oid = branch.git("rev-parse", commit + ":" + branch.script).strip()
    if branch.script == PILOT:
        entry = scripts[PILOT]
        entry.update(
            blob=oid, observed={"empty": "NA"},
            support="Use ask --task low-depth for the whole VCF. Default all or observed with NA.",
            interface="Snakemake --config vcf=FILE [denominator=all|observed]. No observed region mode.",
            example="ask --task low-depth --threshold 10 --missing ignore --denominator observed --empty NA",
            synthetic="For depths 8, 10, . expect 33.33% by default and 50.00% observed. All missing gives NA observed.",
        )
    else:
        scripts[CARRIER] = {
            "task": "carriers", "match": MATCH, "blob": oid,
            "support": "Use ask --task carriers for the whole plain VCF.",
            "interface": "python -I -B carrier_counts.py --vcf FILE --output TSV",
            "environment": "envs/snp_buddies.yaml (snp_buddies_env, Python 3.11 and bcftools 1.17)",
            "assumptions": "One sample per person, complete diploid FORMAT/GT only. No quality filters.",
            "output": "TSV with CHROM, POS (1-based), REF, ALT, carriers for each record and ALT.",
            "side_effects": "One whole-file scan. Requires a fresh output path.",
            "example": "ask --task carriers --ploidy diploid --missing-gt exclude --vcf /example/demo.vcf",
            "synthetic": "For 0/1, 1/1, 1/2, ./. expect three carriers of allele 1 and one of allele 2.",
        }


def refresh_catalog(repo: Path, branch: Branch, report: Review, pub: Publication, *,
                    publisher: Publisher, notifications: Notifications, destination: Path,
                    current: Path = CATALOG) -> Catalog:
    """Stage a separate pin only for an exact, approved tree on protected main.

    The human updates the local snapshot and controls installation of the staged
    catalog. No checkout, fetch, push, approval or merge happens here.
    """
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Use a new catalog path.")
    with branch.writing():
        _check(branch, report, publishing=True)
        if (type(pub) is not Publication or not pub.documented or not branch.notes_current(report.commit)
                or pub.revision != report.commit or pub.request_id != report.request_id
                or pub.base != branch.gap.revision or pub.task != branch.gap.spec()["task"]
                or publisher._read(report.request_id) != pub):
            raise PublicationError("Only the final, checked and documented publication can enter the catalog.")
        base, support, scripts = _metadata(current)
        if pub.base != base:
            raise CatalogError("Recheck this request against the current catalog.")
        login = notifications.selected_login(pub)
        revision = publisher.github.human_merge(pub, login)
        if (type(revision) is not str or not re.fullmatch(SHA, revision) or revision == base
                or git_read(repo, "rev-parse", "--verify", "refs/heads/main").strip() != revision):
            raise CatalogError("Local main does not match the confirmed human merge.")
        git_read(repo, "merge-base", "--is-ancestor", base, revision)
        merged_tree = git_read(repo, "rev-parse", "--verify", revision + "^{tree}")
        if merged_tree != branch.git("rev-parse", "--verify", report.commit + "^{tree}"):
            raise CatalogError("Merged files differ from the checked candidate. Reinspect and repeat review.")
        try:
            validate_notes(branch.file(report.commit, branch.notes), report.digest, script=branch.script)
        except DocumentationError:
            raise CatalogError("The merged notes need a fresh check against the tested script.") from None
        support[branch.notes] = branch.git("rev-parse", report.commit + ":" + branch.notes).strip()
        _entry(branch, report.commit, scripts)
        scripts[branch.script]["reviewed_notes"] = {
            "contract": CONTRACTS[branch.script][1], "source_sha256": report.digest,
            "notes_blob": support[branch.notes],
        }
        data = {"revision": revision, "support": support, "scripts": scripts}
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)
        with tempfile.TemporaryDirectory() as tmp:
            proposed = Path(tmp) / "catalog.yaml"
            proposed.write_text(text, encoding="utf-8")
            checked = load_catalog(repo, proposed)
        if publisher.github.head("main") != revision or branch.tip() != report.commit:
            raise CatalogError("Revision changed during verification. Check the latest main.")
        with destination.open("x", encoding="utf-8") as file:
            file.write(text)
        return checked
