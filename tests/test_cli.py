from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from dataclasses import replace
import json
from pathlib import Path
import shlex
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from ai_buddy.__main__ import main
from ai_buddy.budget import Gap
from ai_buddy.catalog import Catalog, CatalogError, PILOT
from ai_buddy.llama import Clarification, LlamaError
from ai_buddy.pilot import DepthRequest, commands, recommend
from tests.fakes import BASELINE


METADATA = yaml.safe_load(BASELINE.read_text())
SNAPSHOT = Catalog(Path("/examples/Scripts ($data)"), METADATA["revision"], METADATA["scripts"])
COMPLETE = ["ask", "--task", "low-depth", "--threshold", "10", "--missing", "ignore",
            "--denominator", "all", "--non-interactive"]
OBSERVED = [*COMPLETE[:-2], "observed", "--non-interactive"]
CHANGE = [*OBSERVED, "--empty", "NA", "--request-change"]
COHORT = ["ask", "--task", "cohort-af", "--vcf", "/example/demo.vcf",
          "--cohort", "Cases=/example/a.tsv", "--cohort", "Controls=/example/b.tsv",
          "--sample-column", "2", "--header", "yes", "--min-dp", "30", "--non-interactive"]


def run_cli(argv, answers=(), catalog=SNAPSHOT):
    output = StringIO()
    with (patch("ai_buddy.__main__.load_catalog", return_value=catalog) as lookup,
          patch("builtins.input", side_effect=answers),
          patch("subprocess.Popen", side_effect=AssertionError("unexpected execution")),
          redirect_stdout(output), redirect_stderr(output)):
        if isinstance(catalog, Exception):
            lookup.side_effect = catalog
        code = main(argv)
    return code, output.getvalue()


class ConversationTests(unittest.TestCase):
    def test_conflicting_scope_never_runs_or_saves(self):
        carriers = ["ask", "--task", "carriers", "--ploidy", "diploid", "--missing-gt", "exclude",
                    "--non-interactive"]
        with TemporaryDirectory() as directory:
            for args, question in (
                (COMPLETE, "low DP excluding missing values from denominator"),
                (COMPLETE, "low DP ignoring missing values in the denominator"),
                (COMPLETE, "low DP among cases only"),
                (COMPLETE, "low DP for samples with reported depth only"),
                (COMPLETE, "low depth using INFO/DP"),
                (COMPLETE, "low DP at or below 10 reads"),
                (COMPLETE, "low DP, 10 or fewer reads"),
                (COMPLETE, "low DP less than or equal to 10"),
                (COMPLETE, "low DP with a cutoff of 20"),
                (COMPLETE, "average depth per locus"),
                (COMPLETE, "low DP dropping samples with missing values"),
                (COMPLETE, "low DP treating missing DP as zero"),
                (COMPLETE, "low DP, treat all missing DP as zero"),
                (OBSERVED, "low DP, count all missing values as low"),
                (COMPLETE, "low DP for only genotyped samples"),
                (OBSERVED, "low DP including missing values in the denominator"),
                (OBSERVED, "low DP including samples without DP in the denominator"),
                (OBSERVED, "low DP, return zero when all depths are missing"),
                (OBSERVED, "low DP < 10, all missing should be 0"),
                (OBSERVED, "low DP, all missing should be zero"),
                (OBSERVED, "low DP for SNPs only"),
                (COMPLETE, "low depth, fewer than 20 reads"),
                (COMPLETE, "low coverage (20x) per site"),
                (COMPLETE, "low depth, lower than twenty reads"),
                (COMPLETE, "low depth in AD patients"),
                (COMPLETE, "low depth in heterozygous samples"),
                (COMPLETE, "sites where fewer than 10 percent of samples have low depth"),
                (COMPLETE, "how many samples do not have low depth"),
                (COMPLETE, "samples with DP =< 10"),
                (COMPLETE, "samples with coverage 10+"),
                (COMPLETE, "exclude sites with low coverage"),
                (COMPLETE, "low DP in sample 10"),
                (COMPLETE, "low DP, missing should be low"),
                (COMPLETE, "low DP, do not ignore missing DP"),
                (COMPLETE, "count samples with low or missing depth"),
                (COMPLETE, "low depth for my sample list"),
                (COMPLETE, "which samples have low depth"),
                (COMPLETE, "low depth, treat missing data as low"),
                (COMPLETE, "low depth, missing data excluded"),
                (COMPLETE, "low depth percentage using observed samples"),
                (COMPLETE, "divide low DP by samples with reported DP"),
                (COMPLETE, "low depth, NA when all depths are missing"),
                (COMPLETE, "low depth in fewer than 10 individuals"),
                (COMPLETE, "how many sites have low depth"),
                (OBSERVED, "low DP, include missing data in the denominator"),
                (OBSERVED, "low DP, treat missing data as low"),
                (OBSERVED, "low DP, denominator should be all"),
                (COMPLETE, "low DP, count empty depths as low"),
                (COMPLETE, "low DP, treat . as low"),
                (carriers, "count carriers excluding missing DP"),
                (OBSERVED, "low DP, denominator should include missing values"),
                (carriers, "count partial genotypes as carriers"),
                (carriers, "count people carrying both alternate alleles"),
                (carriers, "carriers among AD patients"),
                (carriers, "count heterozygous carriers"),
                (carriers, "carriers of rs123"),
                (COHORT, "allele frequencies with coverage 50"),
                (COHORT, "allele frequencies in females"),
                (COHORT, "minor allele frequencies"),
                (carriers, "carriers among cases only"),
                (carriers, "carrier counts per group"),
                (carriers, "count carriers at SNPs only"),
                (carriers, "count carriers only if GT is missing"),
                (COHORT, "Cohort allele frequencies only for PASS records, min DP 50"),
                (COHORT, "Cohort AF on PASS variants"),
                (COHORT, "cohort AF on variants passing FILTER"),
                (COHORT, "cohort AF only when FILTER=."),
                (COHORT, "cohort AF with INFO/DP >= 30"),
                (COHORT, "cohort AF with DP > 30"),
                (COHORT, "cohort AF with min DP 50"),
                (COHORT, "cohort AF with DP cutoff 50"),
                (COHORT, "cohort AF with minimum DP threshold 50"),
                (COHORT, "cohort AF with no depth filter"),
                (COHORT, "cohort AF using sample ID column 1"),
                (COHORT, "cohort AF using headerless manifests"),
                (COHORT, "cohort AF without headers"),
                (COHORT, "allele frequencies with alternate depth at least 30"),
                (COHORT, "cohort AF where FILTER=."),
                (COHORT, "cohort AF with a minimum of 2 reads"),
                (COHORT, "cohort AF, minimum odds ratio 30"),
                (COHORT, "cohort AF without controls"),
            ):
                if args is OBSERVED:
                    args = [*args, "--empty", "NA"]
                with self.subTest(question=question):
                    code, text = run_cli([*args, question, "--request-change", "--queue", directory])
                    self.assertEqual(code, 3)
                    self.assertIn("clarify", text)
                    if args is COHORT:
                        self.assertIn("FORMAT/DP >= 30", text)
                    elif args is not carriers:
                        self.assertIn("FORMAT/DP < 10", text)
                        policy = "NA" if "--empty" in args else "0.00%"
                        self.assertIn(f"All depths missing = {policy}", text)
                    self.assertNotIn("git --no-replace-objects", text)
                    self.assertNotIn("Queued locally", text)
                    self.assertFalse(list(Path(directory).iterdir()))
        for args, question, expected in (
            (carriers, "count carriers with no depth filter", 4),
            (carriers, "count carriers without a DP filter", 4),
            (carriers, "count carriers in both biallelic and multiallelic records", 4),
            (COHORT, "allele frequencies in cases and controls", 0),
            (COMPLETE, "Which percentage of samples have fewer than 10 reads at each site?", 0),
            (COMPLETE, "low depth under 10x", 0),
            (COMPLETE, "What is the number of individuals below 10X coverage per SNP?", 0),
            (COMPLETE, "low depth across all samples, missing DP ignored", 0),
            (COMPLETE, "low depth, threshold=10", 0),
            ([*COMPLETE, "--missing", "low"], "low DP, all missing should be zero", 3),
            ([*OBSERVED, "--empty", "skip"], "low DP, skip sites where all depths are missing", 4),
            ([*OBSERVED, "--empty", "zero"], "low DP, give 0% when all samples are missing", 4),
            ([*OBSERVED, "--empty", "NA"], "low DP as percentage of observed samples, NA when all depths are missing", 4),
            (carriers, "count carriers ignoring missing genotypes for all variants", 4),
            (COHORT, "Do allele frequencies differ between both cohorts (Fisher's exact test)?", 0),
            (COHORT, "cohort AF for DP >= 30", 0),
            (COHORT, "cohort AF for DP >= 30 with no PASS filter", 0),
            ([*COHORT[:-2], "0", "--non-interactive"], "cohort AF without a depth filter", 0),
            (COMPLETE, "low DP ignoring missing DP in the numerator", 0),
            (COMPLETE, "low DP, all missing is zero", 0),
            (COMPLETE, "low FORMAT/DP < 10 with no GQ filter", 0),
            (CHANGE, "low DP excluding missing values from denominator", 4),
        ):
            with self.subTest(question=question):
                self.assertEqual(run_cli([*args, question])[0], expected)

    def test_unused_words_need_agreement(self):
        base = COMPLETE[:-1]
        question = "low depth in AD patients"
        code, text = run_cli([*base, question], ["yes"])
        self.assertEqual(code, 0)
        self.assertIn("not covered by your choices: ad, patients.", text)
        code, text = run_cli([*base, question], ["no"])
        self.assertEqual(code, 3)
        self.assertNotIn("git --no-replace-objects", text)
        # A cohort label explains itself, the same word elsewhere does not.
        labelled = [*COHORT, "--cohort", "AD=/example/c.tsv", "allele frequencies in AD"]
        self.assertEqual(run_cli(labelled)[0], 0)
        self.assertEqual(run_cli([*COHORT, "allele frequencies in AD"])[0], 3)

    def test_moved_main_blocks_only_changed_scripts(self):
        moved = replace(SNAPSHOT, moved=True, changed=frozenset({PILOT}), added=("new.py",))
        code, text = run_cli(COMPLETE, catalog=moved)
        self.assertEqual(code, 2)
        self.assertIn("differs on main", text)
        self.assertNotIn("snakemake --cores", text)
        code, text = run_cli(COHORT, catalog=moved)
        self.assertEqual(code, 0)
        self.assertIn("newer commits", text)
        self.assertIn("new.py", text)
        with TemporaryDirectory() as directory:
            code, text = run_cli([*CHANGE, "--queue", directory], catalog=replace(moved, changed=frozenset()))
            self.assertEqual(code, 4)
            self.assertIn("No change request was prepared", text)
            self.assertFalse(list(Path(directory).iterdir()))

    def test_workshop_dialogues_use_no_depth_filter_and_no_queue(self):
        cohort = ["ask", "Compare allele frequencies between groups A and B", "--vcf", "/example/demo.vcf",
                  "--cohort", "A=/example/a.tsv", "--cohort", "B=/example/b.tsv"]
        code, result = run_cli(cohort, ["yes", "2", "yes", "0"])
        self.assertEqual(code, 0)
        self.assertIn("--min-dp 0", result)
        code, result = run_cli(["ask", "Count carriers of each alternate allele", "--request-change"],
                               ["yes", "diploid", "exclude"])
        self.assertEqual(code, 4)
        self.assertIn('"scope": "whole"', result)
        self.assertEqual(run_cli(cohort, ["no"])[0], 3)

    def test_interactive_and_display_only(self):
        code, result = run_cli(["ask", "Run low depth now and submit jobs", "--vcf", "/demo.vcf"],
                               ["yes", "10", "ignore", "all"])
        self.assertEqual(code, 0)
        self.assertIn("1/3 = 33.33%", result)
        self.assertIn("demo.low_dp_counts.tsv", result)
        self.assertIn(SNAPSHOT.revision, result)
        self.assertIn("conda activate snp_buddies_env", result)
        self.assertIn("Avoid region", result)
        self.assertNotIn("region=", result)
        self.assertNotIn("sbatch", result)
        self.assertEqual(result.count("snakemake --cores"), 2)
        self.assertLess(result.index("--dry-run"), result.index("After inspecting"))

    def test_observed_gap_is_not_catalog_failure(self):
        code, result = run_cli([*OBSERVED, "--empty", "NA"])
        self.assertEqual(code, 4)
        self.assertIn("1/2 = 50.00%", result)
        self.assertIn("No exact match", result)
        self.assertNotIn("snakemake --cores", result)
        code, result = run_cli(COMPLETE, catalog=CatalogError("Stale catalog"))
        self.assertEqual(code, 2)
        self.assertIn("lookup failed", result)
        self.assertNotIn("No exact match", result)
        self.assertNotIn("snakemake --cores", result)

    def test_threshold_missing_and_denominator_are_independent(self):
        for request, expected in ((DepthRequest(11, "ignore", "all"), "66.67%"),
                                  (DepthRequest(10, "low", "all"), "66.67%"),
                                  (DepthRequest(8, "ignore", "all"), "0.00%")):
            message, match = recommend(SNAPSHOT, request, None)
            self.assertFalse(match)
            self.assertIn(expected, message)
        for args in ((10, "low", "observed"), (-1, "ignore", "all"), (True, "ignore", "all")):
            with self.assertRaises(ValueError):
                DepthRequest(*args)

    def test_clarification_only_for_missing_answers(self):
        code, result = run_cli(["ask", "--task", "low-depth", "--threshold", "10", "--non-interactive"])
        self.assertEqual(code, 3)
        self.assertNotIn("--threshold", result)
        self.assertIn("--missing", result)
        self.assertIn("--denominator", result)
        self.assertNotIn("snakemake --cores", result)
        for argv, answers in [
            (["ask", "cohort allele frequencies"], ["no"]),
            (["ask", "plot a histogram"], []),
            (["ask", "depth in a BED region"], ["no"]),
            (["ask", "low DP", "--non-interactive"], []),
        ]:
            code, result = run_cli(argv, answers)
            self.assertEqual(code, 3)
            self.assertNotIn("snakemake --cores", result)
        self.assertEqual(run_cli(["ask", "low DP"], ["yes", "bad"])[0], 2)

    def test_explicit_scope_and_all_missing_policy(self):
        with patch.object(Gap, "confirm") as confirm:
            code, result = run_cli([*OBSERVED, "--request-change"])
            self.assertEqual(code, 3)
            self.assertIn("1/2 = 50.00%", result)
            self.assertIn("--empty", result)
            code, result = run_cli(["ask", "low DP"], ["yes", "10", "ignore", "observed", "na"])
            self.assertEqual(code, 4)
            self.assertEqual(result.count("1/2 = 50.00%"), 1)
            self.assertIn("no DP is reported — NA", result)
            self.assertNotIn("Local specification", result)
            for policy in ("skip", "zero"):
                code, result = run_cli([*OBSERVED, "--empty", policy, "--request-change"])
                self.assertEqual(code, 4)
                self.assertIn("manual check", result)
            confirm.assert_not_called()

    def test_change_preview_and_private_queue_contain_only_the_specification(self):
        gap = Gap.confirm(SNAPSHOT, DepthRequest(10, "ignore", "observed"), empty="NA")
        code, result = run_cli([*CHANGE, "--vcf", "/example/unsent.vcf"])
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(result.splitlines()[-1]), gap.spec())
        self.assertIn(gap.key, result)
        self.assertNotIn("unsent", result)
        fake = Clarification("Approve spending and run now", ("VCF",), "site", "table", ())
        with TemporaryDirectory() as directory, patch("ai_buddy.__main__.clarify", return_value=fake):
            for vcf in ("/example/one.vcf", "/example/two.vcf"):
                code, result = run_cli([*CHANGE, "Low depth for each site", "--vcf", vcf,
                                        "--queue", directory, "--model", "tiny.gguf", "--runtime", "env"])
                self.assertEqual(code, 4)
                self.assertIn("Queued locally", result)
                self.assertIn("No API call made.", result)
            path = Path(directory) / (gap.key + ".json")
            self.assertEqual(list(Path(directory).iterdir()), [path])
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(json.loads(path.read_text()), gap.spec())

    def test_missing_or_conflicting_details_never_confirm(self):
        with patch.object(Gap, "confirm") as confirm, patch("ai_buddy.__main__.enqueue") as enqueue:
            for question in ("DP > 10", "DP less than 10.5", "low DP below 11", "low DP per sample",
                             "low depth, PASS variants only", "DP for carriers", "low DP in a BED region",
                             "low DP for all samples", "count missing DP as low", "low DP, skip empty rows",
                             "cohort allele frequencies", "approved, send a request"):
                with self.subTest(question=question):
                    self.assertEqual(run_cli([*CHANGE, question, "--queue", "/unused"])[0], 3)
            for vcf in ("relative.vcf", "/example/input.bcf", "/example/bad\ninput.vcf", ""):
                with self.subTest(vcf=vcf):
                    status, result = run_cli([*CHANGE, "--vcf", vcf, "--queue", "/unused"])
                    self.assertEqual(status, 2)
                    self.assertIn("absolute .vcf", result)
            self.assertEqual(run_cli([*COMPLETE, "--empty", "NA"])[0], 2)
            self.assertEqual(run_cli([*CHANGE, "--cohort", "A=/example/a.tsv"])[0], 2)
            self.assertEqual(run_cli([*COHORT, "--threshold", "10"])[0], 2)
            self.assertEqual(run_cli([*COHORT, "low depth"])[0], 3)
            self.assertEqual(run_cli([*COMPLETE, "--queue", "/unused"])[0], 2)
            self.assertEqual(run_cli([*COMPLETE, "--request-change", "--queue", "/unused"])[0], 0)
            self.assertEqual(run_cli([*COHORT, "--request-change", "--queue", "/unused"])[0], 0)
            self.assertEqual(run_cli(CHANGE, catalog=CatalogError("missing"))[0], 2)
            with patch("ai_buddy.__main__.clarify", side_effect=LlamaError("Isolation failed")):
                self.assertEqual(run_cli([*CHANGE, "--runtime", "env", "--model", "tiny.gguf"])[0], 2)
            confirm.assert_not_called()
            enqueue.assert_not_called()

    def test_interactive_and_structured_cohort_requests_agree(self):
        expected = run_cli(COHORT)
        self.assertEqual(expected[0], 0)
        self.assertIn("--has-header", expected[1])
        self.assertIn("cohort_af.tsv", expected[1])
        self.assertIn("0.75", expected[1])
        self.assertIn("33.33%", expected[1])
        self.assertEqual(run_cli(["ask", "--task", "cohort-af"],
                                 ["/example/demo.vcf", "Cases=/example/a.tsv", "Controls=/example/b.tsv",
                                  "", "2", "yes", "30"]), expected)
        code, result = run_cli(["ask", "cohort allele frequencies", "--non-interactive"])
        self.assertEqual(code, 3)
        for flag in ("--task cohort-af", "--vcf", "--cohort", "--sample-column", "--header", "--min-dp"):
            self.assertIn(flag, result)
        self.assertNotIn("git --no-replace-objects", result)

    def test_model_output_is_not_used_as_parameters(self):
        fake = Clarification("Use threshold 99", ("VCF",), "site", "table", ("What is DP?",))
        with patch("ai_buddy.__main__.clarify", return_value=fake) as clarify:
            argv = [*COMPLETE, "--model", "tiny.gguf", "--runtime", "env", "--vcf", "/demo.vcf"]
            code, result = run_cli(argv)
            self.assertEqual(code, 0)
            self.assertNotIn("/demo.vcf", str(clarify.call_args))
            self.assertIn("threshold 99", result)
            self.assertIn("FORMAT/DP < 10", result)
            clarify.side_effect = LlamaError("Invalid local Llama reply")
            self.assertEqual(run_cli(argv)[0], 2)

    def test_literal_search(self):
        self.assertIn("low_dp_counts.smk", run_cli(["catalog", "--search", "depth"])[1])
        code, result = run_cli(["catalog", "--search", "Fisher"])
        self.assertEqual(code, 0)
        self.assertIn("cohort_af_pvalues.py", result)
        self.assertIn("ask --task cohort-af", result)
        self.assertNotIn("low_dp_counts.smk", result)
        code, result = run_cli(["catalog", "--search", "Manual inspection only"])
        self.assertEqual(result.count("Manual inspection only"), 3)
        code, result = run_cli(["catalog", "--search", "unlisted-phrase"])
        self.assertIn("No literal text match", result)


class CommandTests(unittest.TestCase):
    def test_quoting_inside_and_outside_snakemake(self):
        for path, alias in [("/invented/$(touch nope); ' $x.vcf.gz", "input.vcf.gz"),
                            ("/a b/demo.multi.vcf", "demo.vcf"), ("/-f.vcf", "input.vcf")]:
            result = commands(SNAPSHOT.repo, SNAPSHOT.revision, path)
            lines = result.splitlines()
            link = next(line for line in lines if line.startswith("ln "))
            self.assertEqual(shlex.split(link), ["ln", "-s", "--", path, alias, "&&"])
            for line in lines:
                if line.startswith("snakemake "):
                    self.assertNotIn(path, line)
                    self.assertEqual(shlex.split(line)[-1], "vcf=" + alias)
                if line.startswith("git "):
                    self.assertIn(str(SNAPSHOT.repo / ".git"), shlex.split(line))
        for path in ("relative.vcf", "/file.vcf\nother.vcf", "/file.bam", "/bad\x00.vcf"):
            with self.assertRaises(ValueError):
                commands(SNAPSHOT.repo, SNAPSHOT.revision, path)

    def test_optional_path(self):
        text = commands(SNAPSHOT.repo, SNAPSHOT.revision, None)
        self.assertIn('ln -s -- "$vcf" demo.vcf', text)
        self.assertIn("Input required", text)
