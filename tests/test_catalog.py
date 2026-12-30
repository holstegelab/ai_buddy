from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

from tests.fakes import BASELINE
from ai_buddy.catalog import CARRIER, COHORT, DEFAULT_REPO, ENV_FILE, PILOT, CatalogError, git_read, load_catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "example scripts"
        self.repo.mkdir()
        self.path = self.root / "catalog.yaml"
        self.git("init", "-b", "main")
        self.data = yaml.safe_load(BASELINE.read_text())
        for name in [*self.data["support"], *self.data["scripts"]]:
            path = self.repo / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"# invented {name}\n")
        self.git("add", ".")
        self.git("commit", "-m", "synthetic catalog")
        self.data["revision"] = self.git("rev-parse", "HEAD")
        for name in self.data["support"]:
            self.data["support"][name] = self.git("rev-parse", f"HEAD:{name}")
        for name, entry in self.data["scripts"].items():
            entry["blob"] = self.git("rev-parse", f"HEAD:{name}")
        self.path.write_text(yaml.safe_dump(self.data))

    def git(self, *args):
        return subprocess.check_output(
            [shutil.which("git"), "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
             "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.repo, text=True, stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.root)},
        ).strip()

    def test_reads_pinned_main_only(self):
        self.git("switch", "-c", "pending")
        (self.repo / PILOT).write_text("raise RuntimeError('never import me')")
        self.git("commit", "-am", "unreviewed")
        catalog = load_catalog(self.repo, self.path)
        self.assertEqual(catalog.revision, self.data["revision"])
        self.assertEqual(catalog.scripts[PILOT]["match"]["denominator"], "all")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        with self.assertRaisesRegex(CatalogError, "Stale"):
            load_catalog(self.repo, self.path)

    def test_newer_main_flags_only_affected_scripts(self):
        def commit(name):
            (self.repo / name).write_text("# edited\n")
            self.git("add", name)
            self.git("commit", "-m", "synthetic edit")
            return load_catalog(self.repo, self.path, allow_moved=True)

        self.assertFalse(load_catalog(self.repo, self.path, allow_moved=True).moved)
        catalog = commit("README.md")
        self.assertEqual((catalog.revision, catalog.moved), (self.data["revision"], True))
        self.assertEqual((catalog.changed, catalog.added), (frozenset(), ()))
        self.assertEqual(commit("new.py").added, ("new.py",))
        self.assertEqual(commit(COHORT).changed, {COHORT})
        changed = commit(ENV_FILE).changed
        self.assertIn(PILOT, changed)
        self.assertIn("Extract_SNPs.smk", changed)
        with self.assertRaisesRegex(CatalogError, "Stale"):
            load_catalog(self.repo, self.path)

    def test_moved_main(self):
        load_catalog(self.repo, self.path)
        self.git("commit", "--allow-empty", "-m", "changed")
        with self.assertRaisesRegex(CatalogError, "Stale"):
            load_catalog(self.repo, self.path)

    def test_partial_clone_blocks_all_commands(self):
        # A warm inventory must not hide missing files, trees or commits.
        load_catalog(self.repo, self.path)
        ids = {**self.data["support"], **{n: e["blob"] for n, e in self.data["scripts"].items()}}
        ids.update(root=self.git("rev-parse", "HEAD^{tree}"), envs=self.git("rev-parse", "HEAD:envs"),
                   commit=self.data["revision"])
        for name, oid in ids.items():
            with self.subTest(name=name):
                original = self.repo / ".git" / "objects" / oid[:2] / oid[2:]
                hidden = original.rename(self.root / "unavailable")
                try:
                    with self.assertRaises(CatalogError):
                        load_catalog(self.repo, self.path)
                finally:
                    hidden.rename(original)

    def test_promoted_contract_is_independent_of_later_markdown_changes(self):
        notes = "docs/low_dp_counts.md"
        (self.repo / "docs").mkdir()
        (self.repo / notes).write_text("# Reviewed explanation from an earlier template\n")
        self.git("add", notes)
        self.git("commit", "-m", "synthetic promotion")
        self.data["revision"] = self.git("rev-parse", "HEAD")
        self.data["support"][notes] = self.git("rev-parse", "HEAD:" + notes)
        entry = self.data["scripts"][PILOT]
        entry["observed"] = {"empty": "NA"}
        approved = {"contract": "observed-depth-v1", "notes_blob": self.data["support"][notes],
                    "source_sha256": sha256((self.repo / PILOT).read_bytes()).hexdigest()}
        entry["reviewed_notes"] = approved
        self.path.write_text(yaml.safe_dump(self.data))
        with patch("ai_buddy.documentation._render", side_effect=AssertionError("new template")):
            self.assertIn(COHORT, load_catalog(self.repo, self.path).scripts)
        for field in ("contract", "source_sha256", "notes_blob", None):
            entry["reviewed_notes"] = {**approved, field: "changed"} if field else None
            self.path.write_text(yaml.safe_dump(self.data))
            with self.assertRaisesRegex(CatalogError, "contract"):
                load_catalog(self.repo, self.path)
        entry["reviewed_notes"] = approved
        # Updating the pin and even the Git blob alone cannot reapprove changed notes.
        (self.repo / notes).write_text("# Different assumptions\n")
        self.git("commit", "-am", "synthetic changed notes")
        self.data["revision"] = self.git("rev-parse", "HEAD")
        self.data["support"][notes] = self.git("rev-parse", "HEAD:" + notes)
        self.path.write_text(yaml.safe_dump(self.data))
        with self.assertRaisesRegex(CatalogError, "contract"):
            load_catalog(self.repo, self.path)
        (self.repo / notes).write_text("# Reviewed explanation from an earlier template\n")
        (self.repo / PILOT).write_text("# Changed source\n")
        self.git("commit", "-am", "synthetic changed source")
        self.data["revision"] = self.git("rev-parse", "HEAD")
        self.data["support"][notes] = self.git("rev-parse", "HEAD:" + notes)
        entry["blob"] = self.git("rev-parse", "HEAD:" + PILOT)
        self.path.write_text(yaml.safe_dump(self.data))
        with self.assertRaisesRegex(CatalogError, "contract"):
            load_catalog(self.repo, self.path)

    def test_catalog_lists_unsupported_interfaces(self):
        entries = load_catalog(self.repo, self.path).scripts
        for name, entry in entries.items():
            if name in (PILOT, COHORT, CARRIER):
                self.assertIn("ask --task", entry["example"])
            else:
                self.assertIn("Manual inspection", entry["support"])

    def test_stale_entry_and_wrong_biology(self):
        self.data["scripts"][PILOT]["blob"] = "0" * 40
        self.path.write_text(yaml.safe_dump(self.data))
        with self.assertRaisesRegex(CatalogError, "Stale"):
            load_catalog(self.repo, self.path)
        self.data["scripts"][PILOT]["match"]["denominator"] = "observed"
        self.path.write_text(yaml.safe_dump(self.data))
        with self.assertRaisesRegex(CatalogError, "invalid"):
            load_catalog(self.repo, self.path)

    def test_missing_and_malformed(self):
        with self.assertRaises(CatalogError):
            load_catalog(self.root, self.path)
        for malformed in ("!", "[" * 2000 + "]" * 2000, "[]", "revision: null", "scripts: 1"):
            self.path.write_text(malformed)
            with self.assertRaises(CatalogError):
                load_catalog(self.repo, self.path)


@unittest.skipUnless((DEFAULT_REPO / ".git").exists(), "optional sibling checkout absent")
class PilotSourceTests(unittest.TestCase):
    def test_installed_interfaces_match_their_catalog(self):
        from tests.test_carriers import AGREED
        from tests.test_cli import COMPLETE, CHANGE, run_cli

        catalog = load_catalog()
        for args, supported in ((COMPLETE, True), (CHANGE, "observed" in catalog.scripts[PILOT]),
                                (AGREED, CARRIER in catalog.scripts)):
            code, response = run_cli(args, catalog=catalog)
            self.assertEqual(code, 0 if supported else 4)
            self.assertIn(catalog.revision, response)
            self.assertEqual("Local specification" in response, not supported)

    def test_inspected_historical_source(self):
        revision = yaml.safe_load(BASELINE.read_text())["revision"]
        source = git_read(DEFAULT_REPO, "cat-file", "blob", f"{revision}:{PILOT}")
        whole = source.split("bgzip --keep --force")[0]
        for fragment in ('split(\'.\')[0]', r'%CHROM\t%POS[\t%DP]', "total_samples = NF - 2",
                         '$i != "." && $i < 10', "(count / total_samples) * 100", "%.2f%%"):
            self.assertIn(fragment, whole)
        self.assertIn("tmp_filtered.vcf", source)
        env = yaml.safe_load(git_read(DEFAULT_REPO, "cat-file", "blob", f"{revision}:{ENV_FILE}"))
        self.assertEqual(env["name"], "snp_buddies_env")
        self.assertTrue({"bcftools=1.17", "snakemake=7"} <= set(env["dependencies"]))
