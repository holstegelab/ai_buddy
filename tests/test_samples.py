import gzip
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ai_buddy import samples
from ai_buddy.__main__ import CHOICES, GUIDED, _DEPTH, _unsure
from tests.fakes import needs_scripts
from tests.test_cli import run_cli

VCF = ("##fileformat=VCFv4.2\n##FORMAT=<ID=GT,Number=1>\n##FORMAT=<ID=DP,Number=1>\n"
       "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tinv1\tinv2\tinv3\tinv4\n")
CASES = "family\tsample_id\tsex\nF1\tinv1\tF\nF2\tinv2\tM\n"
CONTROLS = "family\tsample_id\tsex\nF3\tinv3\tF\nF4\tabsent\tM\n"
QUESTION = "Compare allele frequencies between cases and controls with depth at least 30"


@needs_scripts
class SampleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def files(self, cases=CASES, controls=CONTROLS, vcf=VCF):
        for name, text in (("a.tsv", cases), ("b.tsv", controls), ("demo.vcf", vcf)):
            (self.folder / name).write_text(text)
        return ["ask", QUESTION, "--vcf", str(self.folder / "demo.vcf"), "--cohort", f"Cases={self.folder}/a.tsv",
                "--cohort", f"Controls={self.folder}/b.tsv"]

    def test_enter_accepts_the_column_header_and_depth(self):
        code, result = run_cli(self.files(), ["yes", "I don't know", "", ""])
        self.assertEqual(code, 0, result)
        for text in ("inv1, inv2", "2 of 2", "1 of 2", "skipped as a header", "--sample-column 2",
                     "--has-header", "--min-dp 30", "Column 2 fits best"):
            self.assertIn(text, result)

    def test_name_number_and_flag_give_the_same_command(self):
        argv = self.files()
        for answer in ("SAMPLE_ID", "2"):
            code, result = run_cli(argv, ["yes", "9", "nothing", answer, "30"])
            self.assertEqual(code, 0, result)
            self.assertIn("--sample-column 2", result)
        code, result = run_cli([*argv, "--task", "cohort-af", "--sample-column", "sample_id", "--min-dp", "30",
                                "--non-interactive"])
        self.assertEqual(code, 0, result)
        self.assertIn("--sample-column 2", result)

    def test_a_depth_that_contradicts_the_question_stops(self):
        self.assertEqual(run_cli(self.files(), ["yes", "", "0"])[0], 3)

    def test_non_interactive_output_has_no_file_content(self):
        code, result = run_cli([*self.files(), "--task", "cohort-af", "--non-interactive"])
        self.assertEqual(code, 3)
        self.assertIn("Suggested: --sample-column 2", result)
        for text in ("inv1", "absent", "F1", "sample_id"):
            self.assertNotIn(text, result)

    def test_no_header_and_gzip(self):
        argv = self.files("inv1\ninv2\n", "inv3\n")
        for name in ("a.tsv", "demo.vcf"):
            with gzip.open(self.folder / f"{name}.gz", "wt") as handle:
                handle.write((self.folder / name).read_text())
            argv = [part + ".gz" if part.endswith(name) else part for part in argv]
        code, result = run_cli(argv, ["yes", "", ""])
        self.assertEqual(code, 0, result)
        self.assertIn("The first row already holds a sample", result)
        self.assertNotIn("--has-header", result)

    def test_stops_on_files_the_script_cannot_use(self):
        for cases, message in (("x,inv1\ny,inv2\n", "not separated by tabs"), ("", "is empty"),
                               ("id\nother\n", "No column of Cases has")):
            code, result = run_cli(self.files(cases, "id\ninv3\n"), ["yes", "1"])
            self.assertEqual(code, 2)
            self.assertIn(message, result)
        code, result = run_cli(self.files("family\tid\nF1\tinv1\nF2\n", CONTROLS), ["yes", "2"])
        self.assertIn("A row of the Cases file has fewer than 2 columns", result)

    def test_two_matching_columns_are_never_guessed(self):
        head = "mother\tperson\n"
        code, result = run_cli(self.files(head + "inv3\tinv1\n", head + "inv4\tinv2\n"), ["yes", "", "person", ""])
        self.assertEqual(code, 0, result)
        self.assertIn("Columns 1, 2 all have names", result)
        self.assertIn("Type the number", result)
        self.assertIn("--sample-column 2", result)
        # A usual name that has fewer matches than another column is no reason to guess.
        head = "sample_id\tmatched\n"
        code, result = run_cli(self.files(head + "inv1\tinv3\nabsent\tinv4\n", head + "inv2\tinv3\n"), ["yes", "", "1", ""])
        self.assertIn("Type the number", result)
        self.assertIn("--sample-column 1", result)

    def test_unusable_inputs_give_a_clear_message(self):
        moved = "sample_id\tx\ninv3\t1\n"
        broken = self.folder / "broken.tsv.gz"
        broken.write_bytes(gzip.compress(b"id\ninv1\n" * 50)[:-12] + b"x" * 12)
        fifo = self.folder / "fifo.tsv"
        os.mkfifo(fifo)
        for files, message in (((CASES, moved), "Move the column"), (("\ufeffinv1\n", "inv3\n"), "byte-order mark"),
                               (("\ninv1\n", "inv3\n"), "is blank"),
                               ((CASES, CONTROLS, VCF.split("\tFORMAT")[0] + "\n"), "no samples")):
            code, result = run_cli(self.files(*files), ["yes"])
            self.assertEqual(code, 2, result)
            self.assertIn(message, result)
        for path in (broken, fifo, self.folder):
            code, result = run_cli([*self.files()[:4], "--cohort", f"Cases={path}"], ["yes"])
            self.assertEqual(code, 2, result)
            self.assertIn("not a readable text table", result)

    def test_a_vcf_that_cannot_be_read_stops(self):
        for text in ("plain text\n", "", VCF.split("\tFORMAT")[0] + "\n"):
            for task in (["--task", "cohort-af"], None):
                argv = [*self.files(vcf=text), *(task or [])]
                if task is None:
                    argv = ["ask", "--task", "low-depth", "--threshold", "10", "--missing", "ignore", "--denominator",
                            "all", *argv[2:4]]
                code, result = run_cli(argv)
                self.assertEqual(code, 2, result)
                self.assertIn("This VCF", result)

    def test_unsure_answers(self):
        for text in ("I don't know", "i don\u2019t remember column numbers by heart", "not sure.", "idk", "no clue", "?", "don't  know", "I am not entirely sure"):
            self.assertTrue(_unsure(text), text)
        for text in ("2", "sample_id", "no", "helpful_id", "Not sure, but I think hg19", "Unsure. hg19"):
            self.assertFalse(_unsure(text), text)

    def test_a_percentage_is_not_a_depth(self):
        for words, found in (("depth at least 30", {30}), ("at least 20x", {20}), ("at least 95% call rate", set()),
                             ("in at least 2 groups", set()), ("DP >= 15", {15})):
            self.assertEqual({int(a or b) for a, b in _DEPTH.findall(words)}, found, words)

    def test_overlap_and_missing_depth_are_reported(self):
        argv = self.files("id\ninv1\n", "id\ninv1\ninv2\n", VCF.replace("ID=DP", "ID=AD"))
        argv[1] = "Compare allele frequencies between cases and controls"
        code, result = run_cli(argv, ["yes", "", ""])
        self.assertEqual(code, 0, result)
        self.assertIn("1 names are in both Cases and Controls", result)
        self.assertIn("--min-dp 0", result)

    def test_terminal_control_characters_are_hidden(self):
        self.files("id\n\x1b[31mred\n")
        item = samples.read([f"Cases={self.folder}/a.tsv"])
        self.assertNotIn("\x1b", samples.overview(item, None))

    def test_every_question_has_help(self):
        self.assertEqual(set(CHOICES), {key for guided in GUIDED.values() for key in guided.choices})
        self.assertTrue(all(choice.text and choice.help for choice in CHOICES.values()))


if __name__ == "__main__":
    unittest.main()
