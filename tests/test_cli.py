from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from dataclasses import replace
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_buddy.__main__ import main
from ai_buddy.budget import Ledger
from ai_buddy.catalog import CatalogError, PILOT
from ai_buddy.llama import LlamaError
from ai_buddy.pilot import DepthRequest, recommend
from tests.fakes import SNAPSHOT, needs_scripts


COMPLETE = ["ask", "--details", "--task", "low-depth", "--threshold", "10", "--missing", "ignore",
            "--denominator", "all", "--non-interactive"]
OBSERVED = [*COMPLETE[:-2], "observed", "--non-interactive"]
COHORT = ["ask", "--details", "--task", "cohort-af", "--vcf", "/example/demo.vcf",
          "--cohort", "Cases=/example/a.tsv", "--cohort", "Controls=/example/b.tsv",
          "--sample-column", "2", "--header", "yes", "--min-dp", "30", "--non-interactive"]


def restated(goal, inputs, unit, output, questions):
    return {"goal": goal, "inputs": inputs, "unit": unit, "output": output, "questions": questions}


def run_cli(argv, answers=(), catalog=SNAPSHOT):
    output = StringIO()
    with (patch("ai_buddy.__main__.load_catalog", return_value=catalog) as lookup,
          patch("ai_buddy.pilot.version", return_value="invented"),
          patch("builtins.input", side_effect=answers), patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}),
          patch("subprocess.Popen", side_effect=AssertionError("unexpected execution")),
          redirect_stdout(output), redirect_stderr(output)):
        if isinstance(catalog, Exception):
            lookup.side_effect = catalog
        code = main(argv)
    return code, output.getvalue()


@needs_scripts
class ConversationTests(unittest.TestCase):
    def test_conflicting_scope_never_gives_a_command(self):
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
            (OBSERVED, "low DP, denominator should include missing values"),
            (COHORT, "allele frequencies with coverage 50"),
            (COHORT, "allele frequencies in females"),
            (COHORT, "minor allele frequencies"),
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
                code, text = run_cli([*args, question])
                self.assertEqual(code, 3)
                self.assertIn("does not match this calculation", text)
                if args is COHORT:
                    self.assertIn("FORMAT/DP >= 30", text)
                else:
                    self.assertIn("FORMAT/DP < 10", text)
                    policy = "NA" if "--empty" in args else "0.00%"
                    self.assertIn(f"A site where no sample has a depth gives {policy}", text)
                self.assertNotIn("conda activate", text)
        for args, question, expected in (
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
            (COHORT, "Do allele frequencies differ between both cohorts (Fisher's exact test)?", 0),
            (COHORT, "cohort AF for DP >= 30", 0),
            (COHORT, "cohort AF for DP >= 30 with no PASS filter", 0),
            ([*COHORT[:-2], "0", "--non-interactive"], "cohort AF without a depth filter", 0),
            (COMPLETE, "low DP ignoring missing DP in the numerator", 0),
            (COMPLETE, "low DP, all missing is zero", 0),
            (COMPLETE, "low FORMAT/DP < 10 with no GQ filter", 0),
        ):
            with self.subTest(question=question):
                self.assertEqual(run_cli([*args, question])[0], expected)

    def test_unused_words_need_agreement(self):
        base = COMPLETE[:-1]
        question = "low depth in AD patients"
        code, text = run_cli([*base, question], ["yes", ""])
        self.assertEqual(code, 0)
        self.assertIn("does not use these words of your question: ad, patients.", text)
        code, text = run_cli([*base, question], ["no"])
        self.assertEqual(code, 3)
        self.assertNotIn("conda activate", text)
        # A cohort label explains itself, the same word elsewhere does not.
        labelled = [*COHORT, "--cohort", "AD=/example/c.tsv", "allele frequencies in AD"]
        self.assertEqual(run_cli(labelled)[0], 0)
        self.assertEqual(run_cli([*COHORT, "allele frequencies in AD"])[0], 3)

    def test_a_script_without_the_expected_settings_is_read_like_any_other(self):
        script = SNAPSHOT.scripts[PILOT]
        older = replace(script, options=tuple(item for item in script.options if item.name != "min_dp"))
        without = {name: item for name, item in SNAPSHOT.scripts.items() if name != PILOT}
        code, text = run_cli(COMPLETE, catalog=replace(SNAPSHOT, scripts={**without, PILOT: older}))
        self.assertEqual(code, 2)
        self.assertIn("Leave out --threshold", text)
        self.assertNotIn("snakemake --jobs", text)
        code, text = run_cli(COMPLETE, catalog=replace(SNAPSHOT, scripts=without))
        self.assertEqual(code, 2)
        self.assertIn("is not in", text)

    def test_workshop_dialogues_use_no_depth_filter(self):
        cohort = ["ask", "Compare allele frequencies between groups A and B", "--vcf", "/example/demo.vcf",
                  "--cohort", "A=/example/a.tsv", "--cohort", "B=/example/b.tsv"]
        code, result = run_cli(cohort, ["yes", "2", "yes", "0"])
        self.assertEqual(code, 0)
        self.assertIn("--min-dp 0", result)
        for question in ("Count carriers of each alternate allele", "How many people carry each variant?"):
            code, result = run_cli([question])
            self.assertEqual(code, 4)
            self.assertIn("counts carriers per alternate allele", result)
            self.assertIn("Ask a bioinformatician", result)
        self.assertEqual(run_cli(cohort, ["no"])[0], 3)

    def test_interactive_and_display_only(self):
        code, result = run_cli(["ask", "--details", "Run low depth now and submit jobs", "--vcf", "/demo.vcf"],
                               ["yes", "10", "ignore", "all"])
        self.assertEqual(code, 0)
        self.assertIn("1/3 = 33.33%", result)
        self.assertIn("demo.low_dp_counts.tsv", result)
        self.assertIn("Script version — invented", result)
        self.assertIn("conda activate snp_buddies_env", result)
        self.assertIn("NOT REVIEWED", result)
        self.assertIn("Not changed by these questions — region", result)
        self.assertNotIn("region=/", result.split("The SNPs_buddy README")[0])
        self.assertIn('--cluster "sbatch -p normal -c 2 -t 12:00:00"', result)
        self.assertEqual(result.count("snakemake --jobs"), 1)

    def test_observed_gap_is_not_catalog_failure(self):
        code, result = run_cli([*OBSERVED, "--empty", "NA"])
        self.assertEqual(code, 4)
        self.assertIn("1/2 = 50.00%", result)
        self.assertIn("No script does exactly this", result)
        self.assertNotIn("snakemake --jobs", result)
        code, result = run_cli(COMPLETE, catalog=CatalogError("no scripts"))
        self.assertEqual(code, 2)
        self.assertIn("Cannot read the SNPs_buddy scripts", result)
        self.assertNotIn("No script does exactly this", result)
        self.assertNotIn("snakemake --jobs", result)

    def test_threshold_missing_and_denominator_are_independent(self):
        for request, expected, supported in ((DepthRequest(11, "ignore", "all"), "66.67%", True),
                                             (DepthRequest(10, "low", "all"), "66.67%", False),
                                             (DepthRequest(8, "ignore", "all"), "0.00%", True)):
            message, match = recommend(SNAPSHOT, request, None)
            self.assertEqual(match, supported)
            self.assertEqual(f"min_dp={request.threshold}\n" in message, supported)
            self.assertIn(expected, request.example())
            self.assertEqual(request.example() in message, not supported)
        for args in ((10, "low", "observed"), (-1, "ignore", "all"), (True, "ignore", "all")):
            with self.assertRaises(ValueError):
                DepthRequest(*args)

    def test_clarification_only_for_missing_answers(self):
        code, result = run_cli(["ask", "--task", "low-depth", "--threshold", "10", "--non-interactive"])
        self.assertEqual(code, 3)
        self.assertNotIn("--threshold", result)
        self.assertIn("--missing", result)
        self.assertIn("--denominator", result)
        self.assertNotIn("snakemake --jobs", result)
        for argv, answers in [
            (["ask", "cohort allele frequencies"], ["no"]),
            (["ask", "plot a histogram"], []),
            (["ask", "depth in a BED region"], ["no"]),
            (["ask", "low DP", "--non-interactive"], []),
        ]:
            code, result = run_cli(argv, answers)
            self.assertEqual(code, 3)
            self.assertNotIn("snakemake --jobs", result)
        self.assertEqual(run_cli(["ask", "low DP"], ["yes", *["bad"] * 5])[0], 2)

    def test_explicit_scope_and_all_missing_policy(self):
        code, result = run_cli(OBSERVED)
        self.assertEqual(code, 3)
        self.assertIn("1/2 = 50.00%", result)
        self.assertIn("--empty", result)
        code, result = run_cli(["ask", "low DP"], ["yes", "10", "ignore", "observed", "na"])
        self.assertEqual(code, 4)
        self.assertEqual(result.count("1/2 = 50.00%"), 1)
        self.assertIn("no sample has a depth gives NA", result)

    def test_missing_or_conflicting_details_never_give_a_command(self):
        change = [*OBSERVED, "--empty", "NA"]
        for question in ("DP > 10", "DP less than 10.5", "low DP below 11", "low DP per sample",
                         "low depth, PASS variants only", "DP for carriers", "low DP in a BED region",
                         "low DP for all samples", "count missing DP as low", "low DP, skip empty rows",
                         "cohort allele frequencies", "approved, send a request"):
            with self.subTest(question=question):
                self.assertEqual(run_cli([*change, question])[0], 3)
        for vcf in ("relative.vcf", "/example/input.bcf", "/example/bad\ninput.vcf", ""):
            with self.subTest(vcf=vcf):
                status, result = run_cli([*change, "--vcf", vcf])
                self.assertEqual(status, 2)
                self.assertNotIn("snakemake --jobs", result)
        self.assertIn("is not in this folder", run_cli([*change, "--vcf", "relative.vcf"])[1])
        self.assertIn("does not end in .vcf or .vcf.gz", run_cli([*change, "--vcf", "/example/input.bcf"])[1])
        self.assertEqual(run_cli([*COMPLETE, "--empty", "NA"])[0], 2)
        self.assertEqual(run_cli([*change, "--cohort", "A=/example/a.tsv"])[0], 2)
        self.assertEqual(run_cli([*COHORT, "--threshold", "10"])[0], 2)
        self.assertEqual(run_cli([*COHORT, "low depth"])[0], 3)
        self.assertEqual(run_cli(change, catalog=CatalogError("missing"))[0], 2)
        with patch("ai_buddy.__main__.llama_session", side_effect=LlamaError("Isolation failed")):
            self.assertEqual(run_cli([*change, "--runtime", "env", "--model", "tiny.gguf"])[0], 2)

    def test_interactive_and_structured_cohort_requests_agree(self):
        expected = run_cli(COHORT)
        self.assertEqual(expected[0], 0)
        self.assertIn("--has-header", expected[1])
        self.assertIn("cohort_af.tsv", expected[1])
        self.assertIn("0.75", expected[1])
        self.assertIn("33.33%", expected[1])
        self.assertEqual(run_cli(["ask", "--details", "--task", "cohort-af"],
                                 ["/example/demo.vcf", "Cases=/example/a.tsv", "Controls=/example/b.tsv",
                                  "", "2", "yes", "30"]), expected)
        code, result = run_cli(["ask", "cohort allele frequencies", "--non-interactive"])
        self.assertEqual(code, 3)
        for flag in ("--task cohort-af", "--vcf", "--cohort", "--sample-column", "--header", "--min-dp"):
            self.assertIn(flag, result)
        self.assertNotIn("conda activate", result)

    def test_model_output_is_not_used_as_parameters(self):
        fake = restated("Use threshold 99", ["VCF"], "site", "table", ["What is DP?"])
        answers = [{"script": "none", "settings": []}, fake]
        with patch("ai_buddy.__main__.llama_session") as session:
            clarify = session.return_value.__enter__.return_value.agent
            clarify.side_effect = answers
            # A context manager must not swallow errors raised inside it.
            session.return_value.__exit__.return_value = False
            argv = [*COMPLETE, "--model", "tiny.gguf", "--runtime", "env", "--vcf", "/demo.vcf"]
            code, result = run_cli(argv)
            self.assertEqual(code, 0)
            self.assertIn("FORMAT/DP < 10", result)
            self.assertNotIn("Script version", run_cli([part for part in argv if part != "--details"])[1])
            clarify.assert_not_called()  # The task is already known, so the model has nothing to add.
            unknown = ["ask", "How noisy is my file?", "--writer", "off", *argv[argv.index("--model"):],
                       "--non-interactive"]
            code, result = run_cli(unknown)
            self.assertEqual(code, 3)
            self.assertIn("threshold 99", result)
            self.assertNotIn("snakemake --jobs", result)
            self.assertNotIn("/demo.vcf", str(clarify.call_args))
            clarify.side_effect = [answers[0], restated("biological question", ["input type"], "unknown",
                                                        "requested result", ["unresolved question?"])]
            self.assertNotIn("reads your question", run_cli(unknown)[1])
            clarify.side_effect = LlamaError("Invalid local Llama reply")
            self.assertEqual(run_cli(unknown)[0], 2)

    def test_literal_search(self):
        self.assertIn("low_dp_counts.smk", run_cli(["scripts", "--search", "depth"])[1])
        code, result = run_cli(["scripts", "--search", "Fisher"])
        self.assertEqual(code, 0)
        self.assertIn("cohort_af_pvalues.py", result)
        self.assertIn("ai_buddy --task cohort-af", result)
        self.assertNotIn("low_dp_counts.smk", result)
        code, result = run_cli(["scripts", "--search", "unlisted-phrase"])
        self.assertIn("No script has this text", result)


    def test_each_command_starts_without_ask(self):
        question = "low depth per site"
        answers = ["yes", "10", "ignore", "all", ""]
        self.assertEqual(run_cli([question], answers), run_cli(["ask", question], answers))
        # Without quotes the words are one question.
        self.assertEqual(run_cli(question.split(), answers), run_cli([question], answers))
        code, text = run_cli([], [question, *answers])
        self.assertEqual(code, 0)
        self.assertIn("min_dp=10", text)
        self.assertEqual(run_cli(["scripts"])[0], 0)
        for argv, shown, hidden in ((["--help"], "\n  --vcf PATH   ", "--gpu-layers"), (["--help-all"], "--gpu-layers", "Common options")):
            output = StringIO()
            with redirect_stdout(output), self.assertRaises(SystemExit) as stop:
                main(argv)
            self.assertEqual(stop.exception.code, 0)
            self.assertIn(shown, output.getvalue())
            self.assertNotIn(hidden, output.getvalue())

    def test_plain_answers_at_the_prompt(self):
        with patch("ai_buddy.__main__.recommend", wraps=recommend) as chosen:
            code, _ = run_cli(["low depth"], ["yes", "10", "no", "all", ""])
            self.assertEqual((code, chosen.call_args.args[1]), (0, DepthRequest(10, "ignore", "all")))
            # Counting a missing depth as low leaves one possible total, which is said and not asked.
            code, text = run_cli(["low depth"], ["yes", "10", "yes"])
            self.assertEqual((code, chosen.call_args.args[1]), (4, DepthRequest(10, "low", "all")))
            self.assertIn("so the percentage divides by all samples", text)

    def test_warnings_come_before_the_command_and_setup_only_with_details(self):
        for argv in (COMPLETE, COHORT):
            short = run_cli([word for word in argv if word != "--details"])[1]
            self.assertLess(short.index("NOT REVIEWED"), short.index("conda activate"))
            self.assertIn("--details", short)
            for text in ("conda env create", "GB of memory"):
                self.assertNotIn(text, short)
                self.assertIn(text, run_cli(argv)[1])


@needs_scripts
class BeginnerTests(unittest.TestCase):
    """What a new user runs into first. Each case gave a wrong command or a lost session before."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        self.folder = os.path.realpath(folder.name)
        os.chdir(self.folder)
        for name, text in (("demo.vcf", "##fileformat=VCFv4.2\n##FORMAT=<ID=DP,Number=1,Type=Integer,Description=\"d\">\n"
                                        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n"),
                           ("cases.tsv", "S1\nS2\n"), ("controls.tsv", "S2\n")):
            Path(name).write_text(text)
        self.script = ["compare allele frequencies", "--script", "cohort_af_pvalues.py", "--non-interactive",
                       "--set", f"vcf={self.folder}/demo.vcf", "--set", f"cohort=Cases={self.folder}/cases.tsv",
                       "--set", "sample_column=1"]

    def test_a_result_never_replaces_an_input_or_an_older_file(self):
        for output in (f"{self.folder}/demo.vcf", "demo.vcf", f"{self.folder}/cases.tsv", f"{self.folder}/controls.tsv"):
            with self.subTest(output=output):
                code, text = run_cli([*self.script, "--set", f"output={output}"])
                self.assertEqual(code, 2)
                self.assertIn("would be overwritten", text)
                self.assertNotIn("sbatch", text)
        self.assertEqual(run_cli([*self.script, "--set", "output=new.tsv"])[0], 0)

    def test_checks_in_the_job_and_before_display_include_home_paths_and_links(self):
        Path("dangling.tsv").symlink_to("absent.tsv")
        with patch.dict(os.environ, {"HOME": self.folder}):
            for output in ("~/demo.vcf", "~/cases.tsv", "controls.tsv", "./controls.tsv", "dangling.tsv"):
                with self.subTest(output=output):
                    code, text = run_cli([*self.script, "--set", f"output={output}"])
                    self.assertEqual(code, 2)
                    self.assertNotIn("sbatch", text)
            code, text = run_cli([*self.script, "--set", "output=~/new table.tsv"])
            self.assertEqual(code, 0, text)
            outer = shlex.split(text[text.index("sbatch "):].split("\n\n")[0])
            guard = outer[outer.index("--wrap") + 1].split(" && python ", 1)[0]
            self.assertIn(self.folder, guard)
            self.assertEqual(subprocess.run(["sh", "-c", guard]).returncode, 0)
            Path("new table.tsv").write_text("keep")
            self.assertNotEqual(subprocess.run(["sh", "-c", guard]).returncode, 0)
            self.assertEqual(Path("new table.tsv").read_text(), "keep")

    def test_guided_output_and_named_cohorts_are_checked_after_merging(self):
        Path("cohort_af.tsv").write_text("S1\n")
        code, text = run_cli(["--task", "cohort-af", "--vcf", "demo.vcf", "--cohort", "Cases=cohort_af.tsv",
                              "--sample-column", "1", "--header", "no", "--min-dp", "0", "--non-interactive"])
        self.assertEqual(code, 2)
        self.assertNotIn("sbatch", text)
        for label in ("Cases", "A_vs_B"):
            code, text = run_cli([*self.script, "--set", f"cohort={label}={self.folder}/controls.tsv",
                                  "--set", "output=new.tsv"])
            self.assertEqual(code, 2)
            self.assertIn("unique group names", text)
            self.assertNotIn("sbatch", text)

    def test_extra_settings_never_disable_question_checks(self):
        depth = ["--script", PILOT, "--vcf", "demo.vcf", "--set", "region=/example/regions.bed", "--non-interactive"]
        self.assertEqual(run_cli(["low depth within a BED region", *depth])[0], 0)
        for flag, value in (("--missing", "low"), ("--denominator", "observed"), ("--threshold", "27")):
            self.assertEqual(run_cli(["low depth", *depth, flag, value])[0], 3)
        for question in ("low depth in cases only", "low depth in a BED region for cases only",
                         "low depth below 20 in a region"):
            code, text = run_cli([question, *depth])
            self.assertEqual(code, 3, text)
            self.assertNotIn("snakemake --jobs", text)
        code, text = run_cli(["cohort AF on PASS variants", *self.script[1:], "--set", "output=new.tsv",
                              "--set", "missing_value=NA"])
        self.assertEqual(code, 3)
        self.assertNotIn("sbatch", text)

    def test_declining_a_named_script_does_not_report_success(self):
        code, text = run_cli(["low depth", "--script", PILOT], ["no"])
        self.assertEqual(code, 3)
        self.assertNotIn("snakemake --jobs", text)

    def test_a_named_script_gets_the_checks_of_the_guided_questions(self):
        depth = ["--script", PILOT, "--set", f"vcf={self.folder}/demo.vcf", "--non-interactive"]
        for question in ("low depth below 20, leave samples without depth out of the percentage",
                         "low depth for samples with reported depth only", "low depth in cases only"):
            with self.subTest(question=question):
                code, text = run_cli([question, *depth])
                self.assertEqual(code, 3)
                self.assertNotIn("snakemake --jobs", text)
        code, text = run_cli(["low depth below 20", *depth, "--set", "min_dp=20"])
        self.assertEqual(code, 0)
        # One job size for a script, whichever way it was chosen.
        self.assertIn("-c 2 -t 12:00:00", text)
        # A list without a header line would lose its first sample.
        code, text = run_cli([*self.script, "--set", "output=new.tsv", "--set", "has_header=yes"])
        self.assertEqual(code, 2)
        self.assertIn("--set has_header=no", text)
        self.assertNotIn("sbatch", text)
        self.assertEqual(run_cli(["cohort AF with DP > 30", *self.script[1:], "--set", "output=new.tsv"])[0], 3)

    def test_paths_are_completed_or_questioned(self):
        code, text = run_cli([*COMPLETE, "--vcf", "demo.vcf"])
        self.assertEqual(code, 0)
        self.assertIn(f"Using {self.folder}/demo.vcf", text)
        self.assertIn(f"vcf={self.folder}/demo.vcf", text)
        code, text = run_cli([*COMPLETE, "--vcf", f"{self.folder}/typo.vcf"])
        self.assertEqual(code, 0)
        self.assertIn("typo.vcf is not on this machine", text)
        # A wrong path is refused before the first question, and each answer is checked when it is given.
        self.assertEqual(run_cli(["low depth", "--vcf", "typo.vcf"], [])[0], 2)
        code, text = run_cli(["low depth"], ["yes", "0", "10", "no", "all", "typo.vcf", "cases.tsv", "demo.vcf"])
        self.assertEqual(code, 0)
        for message in ("whole number of 1 or more", "typo.vcf is not in this folder", "does not end in .vcf or .vcf.gz"):
            self.assertIn(message, text)
        self.assertEqual(run_cli([*COMPLETE[:-1], "--threshold", "0"], [])[0], 2)

    def test_ordinary_words_and_weak_matches(self):
        code, text = run_cli([*COMPLETE, "What percentage of samples have low depth at each site in my exome data, "
                                         "I would like to see poor coverage"])
        self.assertEqual(code, 0)
        self.assertNotIn("does not use these words", text)
        code, text = run_cli(["how many variants are on chromosome 21", "--non-interactive"])
        self.assertEqual(code, 3)
        self.assertIn("No script in SNPs_buddy fits your question well", text)
        with patch("ai_buddy.__main__.LLAMA_ROOT", Path(self.folder)):
            for available in (False, True):
                if available:
                    Path("models").mkdir()
                code, text = run_cli(["how many variants are on chromosome 21"], [""])
                self.assertEqual(code, 3)
                self.assertIn("Ask a bioinformatician", text)
                self.assertEqual("--llama gpu" in text, available)

    def test_check_and_costs(self):
        done = subprocess.CompletedProcess([], 0, "", "Ran 124 tests in 5s\n\nOK\n")
        with patch("ai_buddy.__main__.subprocess.run", return_value=done):
            self.assertIn("All 124 tests pass", run_cli(["check"])[1])
        failed = subprocess.CompletedProcess([], 1, "", "FAIL: test_x (tests.test_cli.X)\nRan 124 tests in 5s\n\nFAILED (failures=1)\n")
        with patch("ai_buddy.__main__.subprocess.run", return_value=failed):
            code, text = run_cli(["check"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL: test_x", text)
        self.assertIn("Show this to a bioinformatician", text)
        with patch("pathlib.Path.home", return_value=Path(self.folder)):
            self.assertIn("nothing was charged", run_cli(["costs"])[1])
            self.assertEqual(run_cli(["costs", "--charged", "1", "x"])[0], 0)
            os.mkdir(".ai_buddy", 0o700)
            Ledger(Path(".ai_buddy/ledger.sqlite3"))
            self.assertEqual(run_cli(["costs", "--charged", "1", "0.26"])[0], 2)
            self.assertEqual(run_cli(["costs", "--charged", "1", "x"])[0], 2)


@needs_scripts
class CommandTests(unittest.TestCase):
    def command(self, vcf, threshold=10):
        return recommend(SNAPSHOT, DepthRequest(threshold, "ignore", "all"), vcf)[0]

    def test_quoting_inside_and_outside_snakemake(self):
        for path, alias in [("/invented/$(touch nope); ' $x.vcf.gz", "input.vcf.gz"),
                            ("/a b/demo.multi.vcf", "demo.vcf"), ("/-f.vcf", "input.vcf")]:
            result = self.command(path)
            link = next(line for line in result.splitlines() if line.startswith("ln "))
            self.assertEqual(shlex.split(link), ["ln", "-s", "--", path, alias, "&&"])
            self.assertIn(f"--config vcf={alias} min_dp=10\n", result)
        result = self.command("/data/my.file.vcf.gz")
        self.assertNotIn("ln -s", result)
        self.assertIn("--config vcf=/data/my.file.vcf.gz min_dp=10\n", result)
        self.assertIn("my.low_dp_counts.tsv", result)
        self.assertIn("my.low_dp_counts.dp_lt_20.tsv", self.command("/data/my.file.vcf.gz", 20))
        for path in ("relative.vcf", "/file.vcf\nother.vcf", "/file.bam", "/bad\x00.vcf"):
            with self.assertRaises(ValueError):
                self.command(path)

    def test_optional_path(self):
        self.assertIn("Replace /path/to/demo.vcf in the command with", self.command(None))
