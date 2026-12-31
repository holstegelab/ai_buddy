"""The folder is read as it is now. Commands run only on invented numbers."""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_buddy import catalog, library
from ai_buddy.catalog import COHORT, DEFAULT_REPO, PILOT, CatalogError, version
from ai_buddy.library import load_catalog
from tests.fakes import SNAPSHOT, needs_scripts


class FolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="invented folder ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), "-c", "user.name=t", "-c",
                                        "user.email=t@example.org", *args], text=True).strip()

    def test_a_missing_or_empty_folder_is_an_error_and_not_a_gap(self):
        for folder in (self.root, self.root / "absent"):
            with self.assertRaisesRegex(CatalogError, "no scripts"):
                load_catalog(folder)

    def test_the_folder_next_to_ai_buddy_is_found_by_each_name_and_through_a_link(self):
        with patch.object(catalog, "__file__", str(self.root / "ai_buddy/ai_buddy/catalog.py")):
            self.assertEqual(catalog._default_repo().name, "SNPs_buddy")
            (self.root / "elsewhere").mkdir()
            (self.root / "elsewhere/tool.R").write_text("# Draw a plot\n")
            (self.root / "snp_buddy").symlink_to(self.root / "elsewhere")
            self.assertEqual(catalog._default_repo().name, "snp_buddy")
        self.assertEqual(list(load_catalog(self.root / "snp_buddy").scripts), ["tool.R"])

    def test_shell_headers_are_bounded_and_symlinks_are_excluded(self):
        script = self.root / "example.sh"
        script.write_bytes(b"#!/bin/sh\n# Summarize input\nexit 0\n" + b"\x00" * 10000)
        (self.root / "alias.sh").symlink_to(script)
        self.assertEqual(len(library.source_text(script)), 8192)
        self.assertEqual(list(library.sources(self.root)), [script])
        self.assertEqual(load_catalog(self.root).scripts[script.name].title, "Summarize input")

    def test_the_version_tells_a_changed_file_from_a_committed_one(self):
        (self.root / "a.R").write_text("# one\n")
        self.assertEqual(version(self.root, "a.R"), "not in Git")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "one")
        self.assertEqual(version(self.root, "a.R"), self.git("rev-parse", "HEAD"))
        (self.root / "a.R").write_text("# two\n")
        self.assertIn("not in Git yet", version(self.root, "a.R"))


@needs_scripts
class CurrentScriptTests(unittest.TestCase):
    """These fail when SNPs_buddy changes something that the guided questions rely on."""

    def test_settings_are_found_also_through_a_function_in_another_file(self):
        for name in (PILOT, "Extract_SNPs.smk"):
            option = SNAPSHOT.scripts[name].option("min_dp")
            self.assertEqual((option.default, option.kind, option.required), ("10", "int", False))
        for name in (PILOT, COHORT):
            self.assertTrue(library.guided(SNAPSHOT.scripts[name]))

    @unittest.skipUnless(shutil.which("awk"), "requires awk")
    def test_low_depth_still_counts_as_the_guided_questions_say(self):
        code = (DEFAULT_REPO / PILOT).read_text()
        self.assertIn(r"%CHROM\t%POS[\t%DP]\n", code)
        program = re.search(r"awk -v min_dp=\{params\.min_dp\} '(.*?)' >", code, re.S)
        self.assertIsNotNone(program, "The counting step changed. Compare it with pilot.py.")
        table = "chr1\t101\t8\t10\t.\nchr1\t102\t.\t.\t.\n"
        for threshold, expected in ((10, "chr1\t101\t1\t33.33%\nchr1\t102\t0\t0.00%\n"),
                                    (11, "chr1\t101\t2\t66.67%\nchr1\t102\t0\t0.00%\n")):
            done = subprocess.run(["awk", "-v", f"min_dp={threshold}", program[1].replace("{{", "{").replace("}}", "}")],
                                  input=table, capture_output=True, text=True, check=True)
            self.assertEqual(done.stdout, expected)
