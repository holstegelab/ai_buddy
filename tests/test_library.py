"""Invented scripts in a private copy of a folder. Nothing is executed and no model is loaded."""

import ast
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_buddy import library
from ai_buddy.__main__ import main
from ai_buddy.catalog import DEFAULT_REPO
from ai_buddy.llama import LlamaError
from tests import real_behind
from tests.fakes import needs_scripts

PROGRAM = '''"""Calculate the percentage of missing genotypes for each sample."""
import argparse
import pandas
LIMIT = 5
parser = argparse.ArgumentParser()
parser.add_argument("--vcf", required=True, help="Input VCF.")
parser.add_argument("-o", "--output", required=True)
parser.add_argument("--max-missing", type=float, default=LIMIT, help="Limit. Default: %(default)s.")
parser.add_argument("--unit", choices=["percent", "count"], default="percent")
parser.add_argument("--group", action="append")
parser.add_argument("--plot", action="store_true")
if __name__ == "__main__":
    raise SystemExit("Reading must never run this.")
'''
WORKFLOW = '''# Annotate each variant with its distance to the closest exon
bed = config["exons"]
old = config.get("unused", 3)
vcf = config.get("vcf")
flank = config.get("flank", 500)
rule all:
    input: "distance.tsv"
rule distance:
    input: vcf, bed
    params: flank = flank
    output: "distance.tsv"
    shell: "bedtools closest -a {input[0]} -b {input[1]} > {output}"
'''
# Styles in which a small mistake gives a command that runs and does something else.
STYLES = '''# Burden test in small windows
import argparse
import common
p = argparse.ArgumentParser()
common.add_common(p)
g = p.add_mutually_exclusive_group(required=True)
g.add_argument("--region")
g.add_argument("--bed")
g = p.add_argument_group("filters")
g.add_argument("--min-gq", type=int, default=20)
g.add_argument("--no-indels", dest="indels", action="store_false")
g.add_argument("--pass-only", action=argparse.BooleanOptionalAction, default=True)
one = p.add_mutually_exclusive_group()
one.add_argument("--snps-only", action="store_true")
one.add_argument("--indels-only", action="store_true")
UNITS = ["tsv", "csv"]
p.add_argument("--output-format", choices=UNITS, required=True)
p.add_argument("--range", nargs=2, type=int)
p.add_argument("--panel", nargs="+")
p.add_argument("--gene", action="append")
p.add_argument("-v", action="count")
p.add_argument("table")
p.set_defaults(min_gq=30)
print(vars(p.parse_args()))
'''


@needs_scripts
class LibraryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="invented_")
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name) / "copy"
        self.repo.mkdir()
        for path in library.sources(DEFAULT_REPO):
            target = self.repo / path.relative_to(DEFAULT_REPO)
            target.parent.mkdir(exist_ok=True)
            target.write_text(library.source_text(path), encoding="utf-8")
        for path in (DEFAULT_REPO / "README.md", *(DEFAULT_REPO / "envs").glob("*.y*ml"),
                     *(DEFAULT_REPO / "config").glob("*.y*ml"), *DEFAULT_REPO.glob("*.y*ml")):
            if path.is_file() and not path.is_symlink() and not path.parent.is_symlink():
                target = self.repo / path.relative_to(DEFAULT_REPO)
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(path, target)

    def ask(self, argv, answers=(), model=None):
        output = StringIO()
        with (patch("ai_buddy.__main__.load_catalog", lambda repo: library.load_catalog(self.repo)),
              patch("builtins.input", side_effect=answers), patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}),
              patch("subprocess.Popen", side_effect=AssertionError("unexpected execution")),
              patch("ai_buddy.__main__.llama_session") as session, redirect_stdout(output), redirect_stderr(output)):
            helper = session.return_value.__enter__.return_value
            session.return_value.__exit__.return_value = False
            helper.agent.side_effect = model
            code = main(["ask", *argv, *(["--llama", "cpu", "--writer", "off"] if model else [])])
        self.prompts = helper.agent.call_args_list
        return code, output.getvalue()

    def words(self, text):
        """The words after the conda line, as the shell sees them."""
        return shlex.split(text.split("conda activate snp_buddies_env &&\n")[1].split("\n\n")[0].replace("\\\n", ""))

    def test_extract_variants_in_a_gene_matches_the_readme_command(self):
        code, text = self.ask(["extract variants in APP"], [""])
        self.assertEqual(code, 0)
        self.assertEqual(self.words(text), [
            "snakemake", "--jobs", "20", "--cluster", "sbatch -n {resources.n} --mem {resources.mem_mb} "
            "-p {resources.partition} -t {resources.time_min}", "--rerun-incomplete", "--conda-frontend", "conda",
            "--keep-going", "--use-conda", "--snakefile", str(self.repo / "Extract_SNPs.smk"), "--config", "gene=APP"])
        self.assertIn("NOT REVIEWED", text)
        self.assertIn("QUAL>20 & FORMAT/DP>min_dp", text)
        self.assertNotIn("genotype_mode", text)  # The script reads it and never uses it.
        code, text = self.ask(["extract variants in TREM2"], [""])
        self.assertIn("`TREM2/FILTRED_TREM2.vcf`", text)
        self.assertNotIn("APP", text)
        code, text = self.ask(["extract variants in TREM2"], ["min_dp=ten", "min_dp=30", ""])
        self.assertIn("--config gene=TREM2 min_dp=30", text)
        self.assertIn("has to be a whole number", text)
        self.assertIn("`TREM2/FILTRED_TREM2.dp_gt_30.vcf`", text)
        self.assertNotIn("`TREM2/FILTRED_TREM2.vcf`", text)

    def test_a_depth_or_option_is_never_dropped_silently(self):
        # The 20 also stands in the fixed quality filter, which says nothing about depth.
        _, text = self.ask(["extract variants in APP with depth at least 20"], [""])
        self.assertIn("mentions a depth of 20, and min_dp is 10", text)
        _, text = self.ask(["extract variants in APP with depth at least 20"], ["min_dp=20", ""])
        self.assertIn("--config gene=APP min_dp=20", text)
        _, text = self.ask(["extract variants in APP", "--min-dp", "20", "--vcf", "/a.vcf"], [""])
        self.assertIn("min_dp=20", text)
        self.assertIn("does not use --vcf", text)

    def test_a_script_is_found_as_soon_as_it_is_in_the_folder(self):
        question = "missing genotypes per sample above 10%"
        self.assertNotIn("missing.py", self.ask([question], ["no", "no"])[1])
        (self.repo / "missing.py").write_text(PROGRAM)
        code, text = self.ask([question], ["max-missing=ten", "unit=reads", "nothing=1", "max-missing=10", "plot=yes", "",
                                           "relative.vcf", "/data/a b.vcf", ""])
        self.assertEqual(code, 0, text)
        for message in ("mentions 10%", "has to be a number", "can be percent, count", "The settings of missing.py are",
                        "Give the full path", "Default: 5.", "pandas is not listed"):
            self.assertIn(message, text)
        words = self.words(text)
        self.assertEqual(shlex.split(words[words.index("--wrap") + 1].split(" && ")[-1]),
                         ["python", str(self.repo / "missing.py"), "--vcf", "/data/a b.vcf", "--output", "missing.tsv",
                          "--max-missing", "10", "--plot"])
        _, text = self.ask([question, "--script", "missing.py", "--set", "vcf=/a.vcf", "--set", "group=A",
                            "--set", "group=B", "--non-interactive"])
        self.assertIn("--set output=...", text)
        code, text = self.ask([question, "--script", "missing.py", "--vcf", "/a.vcf", "--set", "group=A", "--set", "group=B",
                               "--set", "output=x.tsv", "--non-interactive"])
        self.assertEqual(code, 0)
        self.assertIn("--group A \\\n  --group B", text)

    def test_a_workflow_without_a_readme_or_resources(self):
        (self.repo / "distance.smk").write_text(WORKFLOW)
        script = library.read(self.repo)["distance.smk"]
        self.assertEqual({item.name: (item.required, item.default) for item in script.options},
                         {"exons": (True, None), "vcf": (False, None), "flank": (False, "500")})
        code, text = self.ask(["distance to the closest exon"], ["vcf=/a b.vcf", "vcf=/a.vcf", "", "/e.bed"])
        self.assertEqual(code, 0, text)
        self.assertIn("cannot handle spaces", text)
        self.assertIn('--cluster "sbatch -p normal -c 4 -t 24:00:00"', text)
        self.assertIn("--config vcf=/a.vcf exons=/e.bed", text)

    def test_the_real_parser_gets_what_the_screen_shows(self):
        (self.repo / "burden.py").write_text(STYLES)
        (self.repo / "common.py").write_text("def add_common(p):\n    p.add_argument('--vcf', required=True)\n")
        base = ["burden test for TREM2", "--script", "burden.py", "--non-interactive"]
        for item in ("vcf=/a.vcf", "region=chr1", "output_format=csv", "table=/t.tsv"):
            base += ["--set", item]

        def parsed(*settings):
            code, text = self.ask([*base, *(part for item in settings for part in ("--set", item))])
            self.assertEqual(code, 0, text)
            words = self.words(text)
            command = shlex.split(words[words.index("--wrap") + 1])
            done = subprocess.run([sys.executable, "-B", *command[1:]], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            return ast.literal_eval(done.stdout), text

        values, text = parsed()
        self.assertEqual((values["indels"], values["pass_only"], values["min_gq"], values["region"], values["gene"]),
                         (True, True, 30, "chr1", ["TREM2"]))
        for line in ("indels = yes", "pass_only = yes", "min_gq = 30", "cannot set -v"):
            self.assertIn(line, text)
        self.assertNotIn("common.py", library.read(self.repo))
        values, _ = parsed("indels=no", "pass_only=no", "min_gq=5", "range=-5 10", "panel=APP PSEN1", "gene=APP", "gene=SORL1",
                           "snps_only=yes", "indels_only=yes")
        self.assertEqual(values, {
            "vcf": "/a.vcf", "region": "chr1", "bed": None, "min_gq": 5, "indels": False, "pass_only": False,
            "snps_only": False, "indels_only": True, "output_format": "csv", "range": [-5, 10], "panel": ["APP", "PSEN1"],
            "gene": ["APP", "SORL1"], "v": None, "table": "/t.tsv"})
        # Typing a value corrects the suggestion instead of adding to it.
        _, text = self.ask(base[:3], ["gene=APP", "gene+=SORL1", "range=1", "", "region=1", "tsv", "1 2", "t.tsv", "/t.tsv", "/a.vcf"])
        self.assertIn("--gene APP", text)
        self.assertNotIn("--gene TREM2", text)

    def test_snakemake_gets_the_right_type(self):
        rules = self.repo / "rules"
        rules.mkdir()
        (self.repo / "phase.smk").write_text('''configfile: "config/phase.yaml"
vcf = config["vcf"]
ids = config.get("ids", "A").split(",")
mask = config.get("mask", False)
genes = config.get("genes", ["APP", "TREM2"])
print(ids, mask, genes)
include: "rules/phase.smk"
''')
        (rules / "phase.smk").write_text('''rule phase:
    input: vcf
    output: "out"
    threads: 8
    shell: "shapeit {input} {config[fasta]} {config[panel]}"
''')
        (self.repo / "config").mkdir(exist_ok=True)
        (self.repo / "config/phase.yaml").write_text("panel: /path/to/panel.vcf\nlimits: {low: 1}\n")
        scripts = library.read(self.repo)
        self.assertNotIn("rules/phase.smk", scripts)
        base = ["phase", "--script", "phase.smk", "--non-interactive", "--set", "vcf=/a.vcf", "--set", "fasta=/a.fa"]
        self.assertIn("--set panel=...", self.ask(base)[1])
        base += ["--set", "panel=/p.vcf"]
        code, text = self.ask([*base, "--set", "mask=yes", "--set", "genes=APP,SORL1"])
        self.assertEqual(code, 0, text)
        words = self.words(text)
        self.assertEqual(words[words.index("--config") + 1:],
                         ["vcf=/a.vcf", "fasta=/a.fa", "panel=/p.vcf", "mask=True", 'genes=["APP","SORL1"]'])
        self.assertEqual(words[words.index("--configfile") + 1], str(self.repo / "config/phase.yaml"))
        self.assertIn("sbatch -p normal -c 8 -t", text)
        for wrong, message in (("ids=00123", "as a number"), ("ids=12", "as a number"), ("limits=3", "config file")):
            code, text = self.ask([*base, "--set", wrong])
            self.assertEqual(code, 2)
            self.assertIn(message, text)

    def test_the_readme_text_belongs_to_the_right_script(self):
        (self.repo / "samples.py").write_text("# Count heterozygous genotypes\nimport sys\nprint(sys.argv[1])\n")
        (self.repo / "tools").mkdir()
        (self.repo / "tools/hwe.py").write_text(PROGRAM)
        with (self.repo / "README.md").open("a") as readme:
            readme.write("\n## LD heatmap\n\nUse [ld.R](ld.R) after tools/hwe.py.\n"
                         "\n## Tools\n\n### Hardy-Weinberg test\n\nUse [hwe](tools/hwe.py).\n\n**Required config:**\n\n- `--unit=count`\n")
        scripts = library.read(self.repo)
        self.assertEqual(scripts["samples.py"].title, "Count heterozygous genotypes")
        self.assertEqual(scripts["tools/hwe.py"].title, "Hardy-Weinberg test")
        self.assertEqual(library.rank(scripts, "hardy weinberg equilibrium")[0][1], "tools/hwe.py")
        (self.repo / "README.md").unlink()
        scripts = library.read(self.repo)
        # Without a README nothing says which settings are needed, so each one is asked.
        code, text = self.ask(["x", "--script", "Extract_SNPs.smk"], ["", "APP", ""])
        self.assertIn("--config gene=APP", text)

    def test_unusual_files_never_stop_the_search(self):
        for name, code in (("broken.py", "def :"), ("plot.R", "# Draw a histogram of depth\n"), ("tool.py", "import x\n"),
                           ("binary.smk", "\udcff"), ("sub.py", PROGRAM + "\nparser.add_subparsers()\n")):
            (self.repo / name).write_text(code, errors="surrogateescape")
        scripts = library.read(self.repo)
        self.assertNotIn("tool.py", scripts)
        self.assertNotIn("constants.py", scripts)
        self.assertFalse(any(scripts[name].readable for name in ("broken.py", "plot.R", "binary.smk", "sub.py")))
        code, text = self.ask(["draw a histogram"], [""])
        self.assertIn("has no example for it", text)
        self.assertNotIn("Rscript", text)
        with (self.repo / "README.md").open("a") as readme:
            readme.write("\n## Depth histogram\n\nUse [plot.R](plot.R).\n\n```bash\nRscript plot.R in.vcf\n```\n")
        # With the README title only one word matches, which is not enough to offer the script as the answer.
        self.assertIn("No script in SNPs_buddy fits your question well", self.ask(["draw a histogram"], [""])[1])
        text = self.ask(["draw a histogram"], ["1", ""])[1]
        self.assertIn("conda activate snp_buddies_env &&\nRscript plot.R in.vcf", text)
        self.assertIn("srun ", self.ask(["x", "--script", "Extract_samples.py"], [""])[1])

    def test_a_model_can_only_choose_from_the_list_and_the_question(self):
        (self.repo / "missing.py").write_text(PROGRAM)
        question = "How complete is the file /data/x.vcf with limit 7?"
        reply = {"script": "missing.py", "settings": [
            {"name": "vcf", "value": "/data/x.vcf"}, {"name": "max_missing", "value": "7"},
            {"name": "unit", "value": "count"}, {"name": "invented", "value": "7"}]}
        code, text = self.ask([question], ["", ""], model=[reply])
        self.assertEqual(code, 0, text)
        self.assertIn("--vcf /data/x.vcf", text)
        self.assertIn("--max-missing 7", text)
        self.assertNotIn("--unit", text)
        self.assertNotIn("invented=", text)
        self.assertNotIn(str(self.repo), str(self.prompts))
        # An unknown name, a wrong none and a broken reply all fall back to the words of the question.
        for model in ([{"script": "best.py", "settings": []}], [{"script": "none", "settings": []}], [{"x": 1}] * 2):
            self.assertIn("gene=APP", self.ask(["extract variants in APP"], [""], model=model)[1])
        self.assertEqual(self.ask(["extract variants in APP"], [""], model=LlamaError("lost"))[0], 2)

    def test_guided_questions_hold_only_while_the_settings_fit(self):
        argv = ["low depth per site"]
        self.assertIn("min_dp=30", self.ask(argv, ["yes", "30", "ignore", "all", ""])[1])
        self.assertIn("region=/r.bed", self.ask(["low depth within a bed region"], ["region=/r.bed", "", "/a.vcf"])[1])
        path, code = self.repo / "low_dp_counts.smk", (self.repo / "low_dp_counts.smk").read_text()
        path.write_text(code.replace("config.get('region')", "config.get('region')\nlimit = config.get('limit', 10)\nprint(limit)"))
        # A new optional setting is named, so that it is noticed.
        self.assertIn("region, limit", self.ask(argv, ["yes", "10", "ignore", "all", ""])[1])
        path.write_text(code.replace("get_min_dp(config)", "config.get('limit', 10)"))
        for extra in ([], ["--task", "low-depth"]):
            code, text = self.ask([*argv, *extra], ["limit=8", "", "/a.vcf"])
            self.assertEqual(code, 0, text)
            self.assertIn("--config limit=8 vcf=/a.vcf", text)
            self.assertIn("NOT REVIEWED", text)
            self.assertIn("has other settings than the guided questions", text)
        code, text = self.ask([*argv, "--task", "low-depth", "--threshold", "30"])
        self.assertEqual(code, 2)
        self.assertIn("Leave out --threshold", text)

    def test_questions_find_the_script_a_geneticist_would_expect(self):
        scripts = library.read(self.repo)
        for question, name in (("get all TREM2 variants for our WES cohort", "Extract_SNPs.smk"),
                               ("extract variants in SORL1 with depth at least 10", "Extract_SNPs.smk"),
                               ("which positions are poorly covered", "low_dp_counts.smk"),
                               ("give me the variants of two people by sample name", "Sample_by_samplename.smk"),
                               ("extract variants in APP", "Extract_SNPs.smk")):
            with self.subTest(question=question):
                self.assertEqual(library.rank(scripts, question)[0][1], name)

    def test_one_of_two_settings_and_declining(self):
        code, text = self.ask(["extract variants"], ["input_dir=/x", "", "gene=APP; rm", "bed=/a.bed"])
        self.assertEqual(code, 0, text)
        self.assertIn("--config input_dir=/x bed=/a.bed", text)
        self.assertIn("as the README shows it for gene=APP", text)
        code, text = self.ask(["extract variants in APP"], ["no"])
        self.assertEqual(code, 3)
        self.assertIn("No script was chosen", text)
        code, text = self.ask(["extract variants in APP", "--non-interactive"])
        self.assertEqual(code, 3)
        self.assertIn("--script Extract_SNPs.smk", text)
        for argv in (["x", "--script", "../x.py"], ["x", "--set", "gene=APP"], ["x", "--script", "Extract_SNPs.smk", "--set", "genes=A"]):
            self.assertEqual(self.ask(argv)[0], 2)


class NewerTests(unittest.TestCase):
    def test_only_an_older_checkout_of_the_public_project_is_reported(self):
        with TemporaryDirectory() as directory, patch("ai_buddy.library.remote_main") as newest:
            repo = Path(directory)

            def git(*args):
                return subprocess.run(["git", "-C", directory, "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                                      check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "one")
            first = git("rev-parse", "HEAD")
            git("commit", "-q", "--allow-empty", "-m", "two")
            newest.return_value = "a" * 40
            self.assertEqual(real_behind(repo), "")  # No public origin.
            git("remote", "add", "origin", "https://github.com/holstegelab/SNPs_buddy.git")
            self.assertIn("pull", real_behind(repo))
            for commit in ("", first, git("rev-parse", "HEAD")):
                newest.return_value = commit
                self.assertEqual(real_behind(repo), "")
