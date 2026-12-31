"""Verify the display-only cohort interface on a tiny synthetic VCF."""

import csv
from math import comb, isclose
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

from ai_buddy.catalog import COHORT, DEFAULT_REPO
from ai_buddy.pilot import recommend_cohort
from tests.fakes import SNAPSHOT, needs_scripts


def table(vcf="/demo.vcf", cohorts=("Demo=/demo.tsv",), *, column=2, header=True, min_dp=30):
    return recommend_cohort(SNAPSHOT, vcf, list(cohorts), sample_column=column,
                            has_header=header, min_dp=min_dp, details=True)


def argv(text):
    """What the shell of the job would run."""
    outer = shlex.split(text[text.index("sbatch "):text.index("\n\nResult:")])
    command = outer[outer.index("--wrap") + 1]
    guard = "test ! -e cohort_af.tsv && test ! -L cohort_af.tsv && "
    if not command.startswith(guard):
        raise AssertionError("Missing output check inside the job.")
    return shlex.split(command[len(guard):].replace("\\\n", ""))


def options(words):
    """Each option with its values, in any order."""
    return sorted(" ".join(words[2:]).replace(" --", "\n--").split("\n"))


@needs_scripts
class CohortTests(unittest.TestCase):
    def test_warnings_stay_in_the_short_text(self):
        text = table(cohorts=[f"C{i}=/example/{i}.tsv" for i in range(10)])
        self.assertIn("45 pairwise comparisons", text)
        short = text.split("Script version")[0]
        for warning in ("0/2", "p-values below", "FILTER", "incomplete"):
            self.assertIn(warning, short)

    def test_explicit_choices_and_quoted_paths(self):
        vcf = "/made up/$(example) $x; ' odd.vcf.gz"
        names = ["Cases=/made up/a=1.tsv", "Ctrls=/made up/quotes ' and spaces.tsv.gz"]
        text = table(vcf, names, column=1, header=False, min_dp=0)
        self.assertIn("No depth filter", text)
        self.assertIn("cohort_af.tsv", text)
        words = argv(text)
        self.assertEqual(words[:2], ["python", str(SNAPSHOT.repo / COHORT)])
        self.assertEqual(options(words), sorted([f"--vcf {vcf}", f"--cohort {names[0]}", f"--cohort {names[1]}",
                                                 "--sample-column 1", "--min-dp 0", "--output cohort_af.tsv"]))
        self.assertIn("--has-header", argv(table()))

    def test_invalid_cohort_definitions(self):
        for choices in ({"cohorts": []}, {"cohorts": ["A=/a", "A=/b"]}, {"cohorts": ["A_vs_B=/a"]},
                        {"cohorts": ["A_vs=/a", "B=/b", "A=/c", "vs_B=/d"]},
                        {"cohorts": ["-X=/b"]}, {"cohorts": ["X=relative.tsv"]},
                        {"cohorts": ["X=/x\nother.tsv"]}, {"vcf": "x.vcf"}, {"vcf": "/input.bcf"},
                        {"column": 0}, {"header": None}, {"min_dp": -1}):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                table(**choices)

@needs_scripts
class CurrentCohortScript(unittest.TestCase):
    def test_known_bad_gt_and_extreme_fisher_tail_are_not_validated(self):
        # The warnings in pilot.py say this. Remove them there when SNPs_buddy has fixed it.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            names = [f"S{i}" for i in range(40)]
            for label, group in (("A", names[:20]), ("B", names[20:])):
                (folder / f"{label}.tsv").write_text("\n".join(group) + "\n")
            rows = [
                ["1/1"] * 20 + ["0/0"] * 20,
                ["0/2"] + ["./."] * 19 + ["0/0"] * 20,
            ]
            vcf = folder / "test.vcf"
            vcf.write_text("##fileformat=VCFv4.2\n"
                           '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
                           "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t" + "\t".join(names) + "\n"
                           + "".join(f"chr1\t{pos}\t.\tA\tG\t.\tPASS\t.\tGT\t" + "\t".join(calls) + "\n"
                                     for pos, calls in enumerate(rows, 1)))
            args = argv(table(str(vcf), [f"{g}={folder}/{g}.tsv" for g in "AB"], column=1, header=False, min_dp=0))
            subprocess.run([sys.executable, "-B", *args[1:]], cwd=folder, capture_output=True, check=True,
                           env={"HOME": work, "PATH": "/usr/bin:/bin", "TMPDIR": work}, timeout=10)
            with (folder / "cohort_af.tsv").open() as handle:
                extreme, invalid = csv.DictReader(handle, delimiter="\t")
            # Only the two extreme tables have probability <= that of the observed table.
            exact = 2 / comb(80, 40)
            reported = float(extreme["pvalue_A_vs_B"])
            self.assertTrue(isclose(exact, 1.86034e-23, rel_tol=1e-5))
            self.assertGreater(reported, exact * 1_000_000)
            # No valid called alleles in A. The invalid GT still enters the denominator.
            self.assertEqual((invalid["AF_A"], invalid["missingness_pct_A"]), ("0", "95"))

    def test_help_and_synthetic_example(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            env = {"HOME": work, "PATH": "/usr/bin:/bin", "TMPDIR": work}
            help_text = subprocess.check_output([sys.executable, "-IB", str(DEFAULT_REPO / COHORT), "--help"],
                                                cwd=folder, env=env, text=True, timeout=10)
            inputs = {
                folder / "test $x.vcf": """##fileformat=VCFv4.2
##contig=<ID=chr1,length=1000>
##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">
##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Read depth">
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tA\tB\tC\tD\tE
chr1\t101\t.\tA\tG\t.\tPASS\t.\tGT:DP\t0/1:30\t1/1:50\t./.:31\t0/0:31\t0/1:29
chr1\t102\t.\tA\tC,G\t.\tPASS\t.\tGT:DP\t1/2:30\t2|2:40\t0/.:30\t0/0:20\t0/1:.
chr1\t103\t.\tAC\tA\t.\tPASS\t.\tGT:DP\t0/0:30\t0/1:30\t1/1:30\t0/1:30\t1/1:30
""",
                folder / "group A.tsv": "id\tsample\n1\tA\n2\tB\n3\tC\n4\tC\n5\tX\n",
                folder / "group B.tsv": "id\tsample\n6\tD\n7\tE\n",
            }
            for path, content in inputs.items():
                path.write_text(content)
            vcf, one, two = inputs
            args = argv(table(str(vcf), [f"Cases={one}", f"Controls={two}"]))
            for option in (arg for arg in args if arg.startswith("--")):
                self.assertIn(option, help_text)
            result = subprocess.run([sys.executable, "-B", *args[1:]], cwd=folder, env=env,
                                    capture_output=True, text=True, check=True, timeout=10)
            self.assertIn("duplicate sample", result.stderr)
            self.assertIn("not present", result.stderr)
            with (folder / "cohort_af.tsv").open() as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual([r["alt"] for r in rows], ["G", "C", "G"])
            self.assertEqual([r["AF_Cases"] for r in rows], ["0.75", "0.25", "0.75"])
            self.assertEqual([r["AF_Controls"] for r in rows], ["0", "NA", "NA"])
            self.assertAlmostEqual(float(rows[0]["missingness_pct_Cases"]), 100 / 3)
            self.assertEqual(rows[0]["missingness_pct_Controls"], "50")
            self.assertEqual(rows[0]["oddsratio_Cases_vs_Controls"], "inf")
            # At fixed margins a=1 and a=3 each have weight 3, a=2 has weight 9.
            ordinary = (comb(3, 1) * comb(3, 3) + comb(3, 3) * comb(3, 1)) / comb(6, 4)
            self.assertAlmostEqual(float(rows[0]["pvalue_Cases_vs_Controls"]), ordinary)
            self.assertEqual(rows[1]["pvalue_Cases_vs_Controls"], "NA")
            self.assertTrue(all(path.read_text() == content for path, content in inputs.items()))
