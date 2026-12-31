"""New scripts prepared by separate agents. Every reply here is written by hand, no model runs."""

from contextlib import contextmanager
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ai_buddy import newscript, record
from ai_buddy.agents import SKILLS, skill, AgentError, ClaudeTeam, ROLES, checked
from ai_buddy.budget import Ledger
from ai_buddy.newscript import clean, forbidden, same_table
from ai_buddy.spider import Job
from tests.fakes import TEST_RATES, lab_budget, needs_scripts
from tests.test_cli import restated, run_cli


HEAD = ('##fileformat=VCFv4.2\n##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tA\tB\tC\n")
FIRST = {"files": [{"input": "vcf", "content": HEAD + "chr1\t101\t.\tA\tG\t.\tPASS\t.\tGT\t0/1\t./.\t0/0\n"}],
         "table": "sample\tmissing\tpercent\nA\t0\t0.00\nB\t1\t100.00\nC\t0\t0.00\n"}
SECOND = {"files": [{"input": "vcf", "content": HEAD + "chr1\t101\t.\tA\tG\t.\tPASS\t.\tGT\t0/.\t./.\t0/0\n"
                                                       "chr1\t102\t.\tA\tG\t.\tPASS\t.\tGT\t0/0\t0/1\t1/1\n"}],
          "table": "sample\tmissing\tpercent\nA\t1\t50.00\nB\t1\t50.00\nC\t0\t0.00\n"}
CODE = '''"""Count missing genotypes for each sample in a VCF."""
import argparse
import gzip
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vcf", required=True, help="genotypes")
    parser.add_argument("--min-calls", type=int, default=1, help="smallest number of records")
    parser.add_argument("--output", required=True, help="new table")
    args = parser.parse_args()
    handle = gzip.open(args.vcf, "rt") if args.vcf.endswith(".gz") else open(args.vcf, "r")
    names, missing, total = [], [], 0
    with handle:
        for number, line in enumerate(handle, 1):
            fields = line.rstrip("\\n").split("\\t")
            if line.startswith("##"):
                continue
            if line.startswith("#CHROM"):
                names = fields[9:]
                missing = [0] * len(names)
                continue
            if len(fields) != 9 + len(names):
                sys.exit(f"Line {number} has {len(fields)} columns.")
            total += 1
            index = fields[8].split(":").index("GT")
            for column, call in enumerate(fields[9:]):
                # A partly missing genotype counts as missing.
                missing[column] += "." in call.split(":")[index]
    with open(args.output, "x") as out:
        out.write("sample\\tmissing\\tpercent\\n")
        for name, count in zip(names, missing):
            out.write(f"{name}\\t{count}\\t{100 * count / total:.2f}\\n")


if __name__ == "__main__":
    main()
'''
WRONG = CODE.replace('"." in call.split(":")[index]', 'call.split(":")[index] == "./."')
QUESTION = "What share of genotypes is missing for each person in the Exampleton family file S01234?"
SUMMARY = {"working": "", "existing": "none", "goal": "Share of missing genotypes per sample", "input": "VCF",
           "unit": "one sample", "output": "table", "stated": ["use every record"], "questions": []}
DESIGN = {"working": "", "name": "missing_per_sample", "summary": "Count missing genotypes for each sample.",
          "inputs": [{"name": "vcf", "suffix": ".vcf.gz", "description": "genotypes"}],
          "settings": [{"name": "min_calls", "value": "1", "meaning": "smallest number of records"}],
          "rules": ["A partly missing genotype is missing."],
          "columns": [{"name": n, "type": t, "unit": u, "meaning": n} for n, t, u in (
              ("sample", "string", "none"), ("missing", "integer", "genotypes"), ("percent", "number", "percent"))],
          "keywords": ["missingness", "VCF"], "genome_build": "not applicable",
          "assumptions": ["Diploid calls"], "questions": [], "example": FIRST}
SERIOUS = {"serious": True, "problem": "Half calls are ignored.", "evidence": "0/. on line 4"}


class Script:
    """A stand-in for either model. Lists give one reply per call to the role."""

    where = "invented team"

    def __init__(self, **changes):
        self.replies = {"ask": SUMMARY, "design": DESIGN, "write": {"working": "", "code": CODE},
                        "expect": {"working": "", "first_table": FIRST["table"], "second": SECOND, "problems": []},
                        "biology": {"working": "", "problems": [], "limits": ["Few records give unstable values."]},
                        "code": {"working": "", "problems": []}, **changes}
        self.calls = []

    def reply(self, role, material):
        if role in ("match", "clarify"):  # These come before a new script is considered.
            return ({"script": "none", "settings": []} if role == "match" else
                    restated("Something", ["VCF"], "site", "table", []))
        self.calls.append((role, json.loads(json.dumps(material))))
        reply = self.replies[role]
        if isinstance(reply, list):
            reply = reply.pop(0)
        return checked(role, json.loads(json.dumps(reply)))

    def agent(self, system, prompt, schema, max_tokens):
        role = next(role for role, (text, _) in ROLES.items() if text == system)
        return self.reply(role, json.loads(prompt))

    @property
    def order(self):
        return [role for role, _ in self.calls]

    def cost(self):
        return None


# run_cli replaces Popen to prove that a command only displays text.
POPEN = subprocess.Popen


def plain_run(command, timeout):
    """Run the hand-written test scripts without bubblewrap. Production always uses the sandbox."""
    work, output, args = Path(command[0]), command[1], command[2:]
    with POPEN([sys.executable, *args[1:]], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as done:
        log = done.communicate(timeout=30)[0]
    table = work / output
    return {"status": done.returncode, "log": log,
            "table": table.read_text() if table.exists() else None}


def without_sandbox():
    return (patch("ai_buddy.newscript._sandbox", lambda work, runtime, files: [str(work)]),
            patch("ai_buddy.newscript._execute", plain_run))


class WorkTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for item in without_sandbox():
            item.start()
            self.addCleanup(item.stop)
        self.request = {key: SUMMARY[key] for key in ("goal", "input", "unit", "output", "stated")} | {"answers": []}

    def prepare(self, team, answer=None):
        work = newscript.Work(self.root / "scripts", say=lambda text: None)
        return newscript.prepare(team, self.request, answer, work)

    def test_roles_run_in_order_and_the_command_gives_the_expected_table(self):
        team = Script()
        result = self.prepare(team)
        self.assertEqual(team.order, ["design", "expect", "write", "biology", "code"])
        folder = result["folder"]
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        about = (folder / "about.md").read_text()
        for text in ("Not reviewed by a person", "A partly missing genotype is missing", "Diploid calls",
                     "Few records give unstable values"):
            self.assertIn(text, about)
        self.assertFalse((folder / "sent_to_claude.txt").exists())
        data = self.root / "my $data's.vcf"
        data.write_text(SECOND["files"][0]["content"])
        text = newscript.commands(result, {"vcf": str(data)}, Job(1, "02:00:00", "short"))
        job = folder / "missing_per_sample.job.sh"
        self.assertIn("#SBATCH --partition=short\n#SBATCH --nodes=1\n#SBATCH --cpus-per-task=1\n#SBATCH --time=02:00:00", job.read_text())
        # Run the saved job in place of Slurm.
        bin_folder = self.root / "bin"
        bin_folder.mkdir()
        (bin_folder / "sbatch").write_text("#!/bin/bash\nexec bash \"$@\"\n")
        (bin_folder / "sbatch").chmod(0o700)
        (bin_folder / "python").symlink_to(sys.executable)
        self.assertIn("\nexec bwrap --die-with-parent --unshare-net", job.read_text())
        job.write_text(job.read_text().replace(newscript.CONFINE, ""))
        steps = [line for line in text.split("\nResult")[0].splitlines()[1:] if not line.startswith("conda") and line]
        subprocess.run(["bash", "-e"], input="\n".join(steps), text=True, check=True, capture_output=True,
                       env={"PATH": f"{bin_folder}:/usr/bin:/bin"}, timeout=30)
        self.assertEqual((folder / "missing_per_sample.tsv").read_text(), SECOND["table"])
        # The shareable description matches the files and holds no path. The private one has the paths.
        shared = json.loads((folder / "missing_per_sample.metadata.json").read_text())
        table, source = shared["resources"][0], shared["ai_buddy"]["inputs"][0]
        for path, item in ((folder / "missing_per_sample.tsv", table), (data, source)):
            self.assertEqual(item["hash"], "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(item["bytes"], path.stat().st_size)
        self.assertEqual([f["unit"] for f in table["schema"]["fields"]], ["none", "genotypes", "percent"])
        self.assertTrue(shared["id"].startswith("urn:uuid:"))
        self.assertNotIn(str(self.root), json.dumps(shared))
        private = json.loads((folder / "missing_per_sample.provenance.json").read_text())
        self.assertEqual((private["inputs"]["vcf"], private["describes"]), (str(data.resolve()), shared["id"]))
        self.assertIn("First replace /path/to/vcf.vcf in ", newscript.commands(result, {"vcf": "/path/to/vcf.vcf"}))
        with self.assertRaises(ValueError):
            newscript.commands(result, {"vcf": "/bad\npath.vcf"})

    def test_no_agent_sees_what_would_make_its_check_dependent(self):
        team = Script()
        self.prepare(team)
        material = dict(team.calls)
        self.assertNotIn("table", material["expect"]["design"]["example"])
        # The harder example stays hidden from the writer until a script fails it.
        self.assertNotIn("0/.", json.dumps(material["write"]))
        self.assertNotIn("limits", json.dumps(material["code"]))

    def test_failures_go_back_to_the_writer_with_the_evidence(self):
        team = Script(write=[{"working": "", "code": "import os\n"}, {"working": "", "code": WRONG},
                             {"working": "", "code": CODE}])
        self.prepare(team)
        self.assertEqual(team.order, ["design", "expect", "write", "write", "write", "biology", "code"])
        problems = [material["problems"] for role, material in team.calls if role == "write"]
        self.assertEqual(problems[0], [])
        self.assertIn("imports os", problems[1][0])
        self.assertIn("A\t0\t0.00", problems[2][0])
        self.assertIn("A\t1\t50.00", problems[2][0])

    def test_either_reviewer_can_stop_a_script_that_passes_its_examples(self):
        for role, empty in (("biology", {"limits": []}), ("code", {})):
            team = Script(**{role: {"working": "", "problems": [SERIOUS], **empty}})
            with self.assertRaisesRegex(AgentError, "3 attempts.*Half calls"):
                self.prepare(team)
            self.assertEqual(team.order.count("write"), 3)
        for folder in (self.root / "scripts").iterdir():
            self.assertTrue(folder.name.startswith("unfinished"))
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["log.tsv", "request.json"])
        minor = {**SERIOUS, "serious": False}
        result = self.prepare(Script(code={"working": "", "problems": [minor]}))
        self.assertIn("Half calls", " ".join(result["limits"]))

    def test_no_script_when_the_two_calculations_disagree(self):
        other = {"working": "", "first_table": FIRST["table"].replace("100.00", "50.00"), "second": SECOND, "problems": []}
        team = Script(expect=other)
        with self.assertRaisesRegex(AgentError, "could not agree"):
            self.prepare(team)
        self.assertNotIn("write", team.order)
        self.assertIn("different tables", str(team.calls[2][1]["problems"]))
        team = Script(expect=[other, Script().replies["expect"]])
        self.prepare(team)
        self.assertEqual(team.order[:4], ["design", "expect", "design", "expect"])

    def test_the_designer_can_ask_and_bad_names_never_reach_a_command(self):
        question = {"question": "Count half calls as missing?", "suggestion": "yes"}
        team = Script(design=[{**DESIGN, "questions": [question]}, DESIGN])
        self.prepare(team, lambda questions: [q["question"] + " Answer: yes" for q in questions])
        self.assertIn("Answer: yes", str(team.calls[1][1]["request"]["answers"]))
        for change in ({"name": "x; rm"}, {"settings": [{"name": "a", "value": "$(x)", "meaning": ""}]},
                       {"inputs": [{"name": "output", "suffix": ".vcf", "description": ""}]},
                       {"inputs": [{"name": "vcf", "suffix": "/../x", "description": ""}]},
                       {"example": {**FIRST, "files": []}}):
            self.assertIsNotNone(newscript.design_problem({**DESIGN, **change}))
        self.assertIsNone(newscript.design_problem(DESIGN))

    def test_interview_asks_in_rounds_and_recognizes_an_existing_script(self):
        question = {"question": "Which field?", "suggestion": "FORMAT/GT"}
        team = Script(ask=[{**SUMMARY, "questions": [question]}, SUMMARY])
        request = newscript.interview(team, {"request": "x"}, lambda qs: ["Which field? Answer: GT"])
        self.assertEqual(request["answers"], ["Which field? Answer: GT"])
        self.assertEqual(team.calls[1][1]["answers"], ["Which field? Answer: GT"])
        found = Script(ask={**SUMMARY, "existing": "carriers"})
        self.assertEqual(newscript.interview(found, {}, None, {"carriers": "text"}), "carriers")
        self.assertIsInstance(newscript.interview(found, {}, None), dict)
        with self.assertRaisesRegex(AgentError, "open questions"):
            newscript.interview(Script(ask={**SUMMARY, "questions": [question]}), {}, lambda qs: ["same"])


class FairTests(unittest.TestCase):
    def test_a_design_without_a_clear_table_is_sent_back(self):
        columns = DESIGN["columns"]
        position = {"name": "start", "type": "integer", "unit": "base", "meaning": "first base"}
        chrom = {"name": "chrom", "type": "string", "unit": "none", "meaning": "chromosome"}
        self.assertIn("header", newscript.design_problem({**DESIGN, "columns": [*columns, position]}))
        for change, text in (({"keywords": ["one"]}, "keywords"), ({"genome_build": " "}, "genome build"),
                             ({"columns": [{**columns[0], "unit": ""}, *columns[1:]]}, "unit"),
                             ({"columns": [{**columns[0], "name": "Sample ID"}, *columns[1:]]}, "snake_case"),
                             ({"columns": columns[:2]}, "header"), ({"columns": [*columns, chrom, position]}, "1-based"),
                             ({"columns": [*columns, chrom, {**position, "unit": "1-based position"}]}, "genome build"),
                             ({"name": "record"}, "record")):
            with self.subTest(change=change):
                self.assertIn(text, newscript.design_problem({**DESIGN, **change}))

    def test_tables_must_match_their_description(self):
        def problem(*lines):
            return record.table_problem([line + "\n" for line in lines], DESIGN["columns"])

        head = "sample\tmissing\tpercent"
        self.assertIsNone(problem(head, "A\t0\t1e-05", "B\tNA\tNA"))
        for lines in ((), (head.upper(),), (head, "A\t0"), (head, "A\t1.5\t0"), (head, "A\t\t0"), (head, "A\t0\tnan")):
            with self.subTest(lines=lines):
                self.assertIsNotNone(problem(*lines))
        self.assertNotIn("S01234", problem(head, "A\tS01234\t0"))
        self.assertIn("CRLF", problem(head + "\r", "A\t0\t0\r"))

    def test_the_checker_repairs_its_own_example(self):
        good = Script().replies["expect"]
        bad = {**good, "second": {**SECOND, "table": SECOND["table"].replace("50.00", "")}}
        team = Script(expect=[bad, good])
        with TemporaryDirectory() as tmp:
            work = newscript.Work(Path(tmp), say=lambda text: None)
            _, _, repaired = newscript._design(team, {**SUMMARY, "answers": []}, None, work)
        self.assertEqual(team.order, ["design", "expect", "expect"])
        self.assertEqual(repaired, SECOND)
        self.assertIn("NA", str(team.calls[2][1]["problems"]))

    def test_shareable_text_is_filtered(self):
        design = {**DESIGN, "genome_build": "GRCh38 /project/x/ref.fa", "assumptions": ["Only S01234 from lab_x"]}
        text = json.dumps(newscript._metadata(design, {**SUMMARY, "unit": "row of /data/a.vcf"}, CODE, [], Script(), {"lab_x"}))
        for private in ("/project", "/data/", "S01234", "lab_x"):
            self.assertNotIn(private, text)

    def test_scripts_must_explain_themselves(self):
        self.assertEqual(newscript.undocumented(CODE, DESIGN), [])
        self.assertEqual(len(newscript.undocumented(CODE.replace('help="genotypes"', 'help=""'), DESIGN)), 1)
        self.assertEqual(len(newscript.undocumented("x = 1", DESIGN)), 4)

    def test_the_recorder_refuses_changed_scripts_and_wrong_tables(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "in.vcf").write_text(SECOND["files"][0]["content"])
            shutil.copy(record.__file__, folder)

            def run(code, described=None):
                (folder / "s.py").write_text(code)
                about = newscript._metadata({**DESIGN, "name": "s"}, SUMMARY, described or code, [], Script())
                (folder / "metadata.json").write_text(json.dumps(about))
                return subprocess.run([sys.executable, "-I", "-B", "record.py", "s.py", "--vcf", "in.vcf",
                                       "--min-calls=1", "--output", "out.tsv"], cwd=folder, capture_output=True, text=True)

            self.assertIn("was changed", run(CODE, "x = 1").stderr)
            self.assertFalse((folder / "out.tsv").exists())
            self.assertIn("header", run(CODE.replace("sample\\tmissing", "person\\tmissing")).stderr)
            self.assertFalse((folder / "out.metadata.json").exists())
            self.assertIn("Already there", run(CODE).stderr)
            (folder / "out.tsv").unlink()
            self.assertEqual(run(CODE).returncode, 0)
            for name in ("in.vcf", *(f"out.{end}" for end in ("tsv", "metadata.json", "provenance.json"))):
                (folder / name).unlink()
            done = run(CODE)
            self.assertIn("in.vcf: No such file", done.stderr)
            self.assertNotIn("Traceback", done.stderr)

    def test_every_agent_gets_its_skills_and_their_source_is_kept(self):
        self.assertEqual({*SKILLS, "match", "clarify"}, set(ROLES))
        folder = Path(record.__file__).with_name("skills")
        used = {name for names in SKILLS.values() for name in names}
        self.assertEqual(used, {path.stem for path in folder.glob("*.md")})
        for role, names in SKILLS.items():
            for name in names:
                self.assertIn(skill(name), ROLES[role][0])
            # Leave room in the context of the local model.
            self.assertLess(len(ROLES[role][0]), 9000)
        for name in used - {"fair-data"}:
            header = (folder / f"{name}.md").read_text().split("\n---\n")[0]
            self.assertRegex(header, r"source: https://github.com/\S+/blob/[0-9a-f]{40}/")
            self.assertTrue((folder / header.split("see ")[1].split("\n")[0]).is_file())


class GuardTests(unittest.TestCase):
    def test_safety_check_accepts_the_example_and_refuses_side_effects(self):
        self.assertEqual(forbidden(CODE), [])
        self.assertEqual(forbidden("import re\nm = re.match('a', 'a').group(0).replace('a', 'b')\n"), [])
        self.assertEqual(forbidden("from __future__ import annotations\nfrom dataclasses import dataclass\n"
                                   "from collections.abc import Iterable\nfrom operator import itemgetter\n"
                                   "class A:\n    def f(self):\n        self._x = type(self).__name__\n"
                                   "class E(ValueError):\n    def __init__(self):\n        super().__init__(1)\n"
                                   "for input in [__doc__]:\n    print(input)\n"), [])
        for source in ("import os", "import subprocess", "from pathlib import os", "import gzip\ngzip.os.system('x')",
                       "import gzip\nx = gzip\nx.os.remove('a')", "open('a', 'w')", "open('a', mode='a')",
                       "open('a', m)", "open(*x)", "open('a', **k)", "f = open\nf('a', 'w')",
                       "from gzip import open", "import gzip\ngzip.open('a', 'wb')", "import gzip as g\ng.open('a', 'w')",
                       "import io\nio.open('a', 'w')", "from pathlib import Path\nPath('a').open('w')",
                       "from pathlib import Path\nPath('a').unlink()", "from pathlib import Path\nPath('a').replace('b')",
                       "from pathlib import Path\nPath('a').write_text('b')", "eval('1')", "getattr(x, 'y')",
                       "__import__('os')", "().__class__", "import sys\nsys.modules['os']", "import argparse\nargparse._os",
                       "import argparse\nargparse.FileType('w')", "from . import x", "import urllib.request",
                       "from pathlib import Path\nPath('a').replace(*['b'], *[])", "g = (x for x in ())\ng.gi_frame",
                       "import string\nstring.Formatter()", "match f:\n    case object(__builtins__=b): pass",
                       "type(open('a', 'rb', 0))('b', 'w')", "t = type\nt(x)",
                       "import statistics as m\nm.sys\nimport re as m", "import collections.abc", "def f(:", "x = '\u00e9'", "x = 1\n" * 30000):
            with self.subTest(source=source[:60]):
                self.assertTrue(forbidden(source))

    def test_tables_allow_rounding_but_not_different_counts(self):
        self.assertTrue(same_table("a\tb\n1\t33.33\n", "a\tb\n1\t33.3333"))
        for other in ("a\tb\n2\t33.33", "a\tb\n1\t33.5", "a\tb\n1\tNA", "a\tb\n1\t33.33%", "a\tb", "a\tb\n1\t33.33\tx", ""):
            self.assertFalse(same_table("a\tb\n1\t33.33\n", other))
        self.assertFalse(same_table("n\n1000000", "n\n1000001"))
        self.assertFalse(same_table("p\n0.0", "p\n0.0001"))

    def test_private_details_are_replaced_and_genetics_is_kept(self):
        words = newscript.private_words(["/project/lab_x/Data/chr21.cohortZ.vcf"], ["Memory_clinic"])
        for text in ("file /project/lab/a.vcf now", "open ~/x.tsv", "sample S01234", "id AD-2019-0044", "ask a.b@example.invalid",
                     "born 12-03-1950", "number 123456789", "in lab_x", "the memory_clinic group", "data.vcf.gz",
                     "sample AD12", "patient 7654321", "P07", "AD-19-07", "12_34_56", "id 01234", "FAM0012", "cohortZ",
                     "Memory clinic", "HTTPS://example.invalid/a", "s3://bucket/a", "../study/x", "batch2/ADcohort/calls", "calls.VCF", "x.RData",
                     "12 March 1950", "+1 202 555 0147"):
            with self.subTest(text=text):
                self.assertIn("[removed]", clean(text, words))
        keep = ("Count GT 0/1 and ./. on chr21 with DP < 10, GQ >= 20, REF/ALT, rs429358, GRCh38, TMEM106B, APOE4, "
                "500kb windows, chr19:44908684, 1000 reads, chr19 from 44905791 to 44909393, p.Cys130Arg, V717I, "
                "c.1234G>A, 19-44908684-T-C, 1e-100, 1e-05, 0.001, 0.001/0.01/0.05, 100-kb, KRT222, GPR158, CD163, MIR137HG, "
                "LOC105377, HG002, NA12878, T2T-CHM13, HLA-A*02:01, missing genotypes, 0/1/1, A/C/G/T, windows of 1000000 bp, 1,000,000 bp, NKX2-5, KRTAP10-1, IGHV3-23, "
                "missing/partial/complete, REF/ALT/QUAL, samples 1000-2000, 1000 Genomes, COVID-19")
        with self.assertRaisesRegex(AgentError, "too long"):
            clean("a " * 1000)
        self.assertEqual(clean(keep, words), keep)
        removed = []
        self.assertEqual(clean({"a": ["S01234"]}, words, removed), {"a": ["[removed]"]})
        self.assertEqual(removed, ["a code that looks like a sample name"])

    def test_replies_with_other_fields_or_terminal_codes_are_unusable(self):
        good = {"working": "", "code": "x = 1\n\ty"}
        self.assertEqual(checked("write", good), good)
        for bad in ({"code": "x"}, {**good, "extra": ""}, {**good, "code": 1}, {**good, "code": "\x1b[2J"}, [], None):
            with self.assertRaises(AgentError):
                checked("write", bad)

    def test_job_limits(self):
        self.assertEqual(Job(2, "12:00:00").change(cores=4, partition="short"), Job(4, "12:00:00", "short"))
        for values in ((0, "1:00:00"), (61, "1:00:00"), (9, "1:00:00", "short"), (1, "121:00:00"), (1, "00:00:00"),
                       (1, "13:00:00", "short"), (1, "1h"), (1, "1:00:00", "gpu"), (True, "1:00:00")):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Job(*values)
        self.assertEqual(Job(4, "24:00:00").change(partition="short"), Job(4, "12:00:00", "short"))
        with self.assertRaises(ValueError):
            Job(1, "1:00:00").script("x", "one\ntwo")


class FakeClaude:
    """The two SDK methods in use. Replies come from the same hand-written team."""

    def __init__(self, team, **change):
        self.messages, self.team, self.change = self, team, change
        self.sent = []

    def count_tokens(self, **options):
        self.sent.append(options)
        return SimpleNamespace(input_tokens=1000)

    def create(self, *, max_tokens, **options):
        self.sent.append(options)
        if self.change.get("error"):
            raise self.change["error"]
        text = json.dumps(self.team.agent(options["system"], options["messages"][0]["content"], None, max_tokens))
        values = dict(type="message", role="assistant", stop_reason="end_turn", model=options["model"],
                      content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)],
                      usage=SimpleNamespace(input_tokens=1000, output_tokens=2000, cache_read_input_tokens=0,
                                            cache_creation_input_tokens=0))
        return SimpleNamespace(**{**values, **self.change})


class ClaudeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ledger = Ledger(self.home / "ledger.sqlite3", shared=lab_budget(self.home))
        self.allowance = "20"

    def team(self, client):
        self.records = []
        return ClaudeTeam(client, self.ledger, "a" * 64, lambda *item: self.records.append(item),
                          Decimal(self.allowance))

    def test_each_role_is_one_recorded_call_under_the_same_request(self):
        client = FakeClaude(Script())
        team = self.team(client)
        for role in ("ask", "code"):
            team.reply(role, {"x": 1})
        history = self.ledger.history("a" * 64)
        self.assertEqual([call["outcome"] for call in history], ["received"] * 2)
        self.assertEqual(history[1]["correction_of"], history[0]["id"])
        self.assertEqual(team.cost(), Decimal("0.088"))
        self.assertEqual([role for role, _ in self.records], ["ask", "code"])
        self.assertEqual(client.sent[0], client.sent[1])
        self.assertNotIn("tools", client.sent[1])
        # A second attempt at the same request adds to the same total but reports only its own cost.
        self.assertEqual(self.team(client).cost(), 0)

    def test_failures_stop_without_a_second_call(self):
        for change in (dict(error=TimeoutError()), dict(stop_reason="refusal", content=[]), dict(stop_reason="max_tokens"),
                       dict(model="claude-other"), dict(content=[SimpleNamespace(type="text", text="{}")])):
            with self.subTest(change=str(change)):
                client = FakeClaude(Script(), **change)
                self.ledger.path.unlink()
                self.ledger = Ledger(self.ledger.path, shared=self.ledger.shared)
                with self.assertRaises(AgentError):
                    self.team(client).reply("ask", {})
                self.assertEqual(len(client.sent), 2)
                self.assertEqual(len(self.ledger.history("a" * 64)), 1)

    def test_personal_allowance_alone_never_enables_remote_calls(self):
        client = FakeClaude(Script())
        self.ledger = Ledger(self.ledger.path)
        with self.assertRaisesRegex(AgentError, "shared lab balance"):
            self.team(client).reply("ask", {})
        self.assertEqual((client.sent, self.records), ([], []))

    def test_lab_limit_is_rechecked_after_counting_before_generation(self):
        client = FakeClaude(Script())
        lab = self.home / "small"
        lab.mkdir()
        self.ledger = Ledger(self.ledger.path, shared=lab_budget(lab, available=Decimal(1)))
        second = Ledger(self.home / "other.sqlite3", shared=self.ledger.shared)
        month = second.clock().strftime("%Y-%m")
        second.set_month(month, allowance=Decimal(100))

        def count(**options):
            decision = second.reserve("other", rates=TEST_RATES, estimated_input=900000,
                                      max_tokens=50000, margin=Decimal("0.05"))
            self.assertEqual(decision.status, "reserved")
            return SimpleNamespace(input_tokens=1000)

        with patch.object(client, "count_tokens", count), self.assertRaisesRegex(AgentError, "monthly allowance"):
            self.team(client).reply("ask", {})
        self.assertEqual(client.sent, [])
        self.assertEqual(self.ledger.history("a" * 64), [])

    def test_limits_stop_before_anything_is_sent(self):
        client = FakeClaude(Script())
        self.allowance = "0"
        with self.assertRaisesRegex(AgentError, "monthly allowance"):
            self.team(client).reply("ask", {})
        self.assertEqual((client.sent, self.records), ([], []))
        self.allowance = "100"
        team = self.team(client)
        with self.assertRaisesRegex(AgentError, r"pass \$5"):
            for _ in range(200):
                team.reply("ask", {})
        # Finished calls count at their real price, so many normal calls fit.
        self.assertGreater(len(self.ledger.history("a" * 64)), 40)
        self.assertLess(sum(call["committed"] for call in self.ledger.history("a" * 64)), Decimal(5))


@needs_scripts
class ConversationTests(unittest.TestCase):
    """The whole command with an invented local model and an invented Claude."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for item in (*without_sandbox(), patch("pathlib.Path.home", return_value=self.home),
                     patch.dict(os.environ, {"AI_BUDDY_LAB_LEDGER": str(lab_budget(self.home))}),
                     patch("ai_buddy.__main__.sleep")):
            item.start()
            self.addCleanup(item.stop)

    def with_job(self, reply):
        """Show the saved job files after the printed text."""
        return reply[0], reply[1] + "".join(path.read_text() for path in self.home.rglob("*.job.sh"))

    def ask(self, local, args, answers=(), claude=None):
        @contextmanager
        def session(**options):
            self.options = options
            yield local

        with patch("ai_buddy.__main__.llama_session", session):
            if claude is None:
                return self.with_job(run_cli(["ask", *args], answers))
            with (patch("ai_buddy.__main__.hosted_client", lambda **_: _yield(claude))):
                return self.with_job(run_cli(["ask", *args, "--writer", "claude"], answers))

    def test_gpu_node_asks_writes_and_prints_a_ready_command(self):
        question = {"question": "Is a half call missing?", "suggestion": "yes"}
        local = Script(ask=[{**SUMMARY, "questions": [question]}, SUMMARY])
        code, text = self.ask(local, ["--llama", "gpu", QUESTION, "--vcf", "/data/a b.vcf", "--cores", "1"], [""])
        self.assertEqual(code, 0, text)
        self.assertEqual(local.order, ["ask", "ask", "design", "expect", "write", "biology", "code"])
        self.assertEqual(self.options["context"], 32768)
        self.assertIn("NOT REVIEWED BY A PERSON", text)
        self.assertIn("Nothing leaves this machine", text)
        line = next(line for line in text.splitlines() if line.startswith("exec bwrap")).removeprefix(newscript.CONFINE)
        self.assertEqual(shlex.split(line), ["python", "-I", "-B", "record.py", "missing_per_sample.py", "--vcf", "/data/a b.vcf",
                                             "--min-calls=1", "--output", "missing_per_sample.tsv"])
        self.assertIn("#SBATCH --cpus-per-task=1", text)
        self.assertNotIn("/data/a b", json.dumps(local.calls))

    def test_claude_gets_a_cleaned_summary_and_never_the_question(self):
        local = Script(ask={**SUMMARY, "goal": "Missing genotypes in S01234", "stated": ["read /data/x.vcf"]})
        client = FakeClaude(Script())
        code, text = self.ask(local, ["--llama", "cpu", QUESTION], ["/data/real.vcf.gz"], client)
        self.assertEqual(code, 0, text)
        self.assertEqual(local.order, ["ask"])
        self.assertEqual(client.team.order, ["ask", "design", "expect", "write", "biology", "code"])
        sent = json.dumps(client.sent)
        for private in ("Exampleton", "S01234", "/data/", "real.vcf"):
            self.assertNotIn(private, sent)
        self.assertIn("Missing genotypes in [removed]", sent)
        self.assertIn("Left out of the request to Claude", text)
        self.assertIn("Claude cost for this request, about $0.26", text)
        self.assertIn("--vcf /data/real.vcf.gz", text)
        folder = next((self.home / "ai_buddy_scripts").iterdir())
        self.assertIn("[removed]", (folder / "sent_to_claude.txt").read_text())

    def test_a_cleaned_answer_is_shown_and_can_be_rephrased(self):
        question = {"question": "Which samples?", "suggestion": "all"}
        client = FakeClaude(Script(ask=[{**SUMMARY, "questions": [question]}, SUMMARY]))
        code, text = self.ask(Script(), ["--llama", "cpu", QUESTION], ["only sample AD12", "only cases", ""], client)
        self.assertEqual(code, 0, text)
        self.assertIn("Left out of the request to Claude", text)
        self.assertIn("Which samples? Answer: only cases", json.dumps(client.sent))
        self.assertNotIn("AD12", json.dumps(client.sent))

    def test_existing_scripts_and_missing_writers_keep_the_old_answers(self):
        local = Script(ask={**SUMMARY, "existing": "low-depth"})
        code, text = self.ask(local, ["--llama", "gpu", "How well were people sequenced?"], ["yes", "10", "ignore", "all", "yes", ""])
        self.assertEqual(code, 0, text)
        self.assertIn("--config vcf=/path/to/demo.vcf min_dp=10", text)
        self.assertEqual(local.order, ["ask"])
        code, text = self.ask(local, ["--llama", "cpu", QUESTION])
        self.assertEqual(code, 3)
        self.assertIn("ANTHROPIC_API_KEY loaded", text)
        with patch("ai_buddy.newscript._execute", side_effect=newscript.SandboxError("broken")):
            code, text = self.ask(local, ["--llama", "gpu", QUESTION])
        self.assertEqual(code, 3)
        self.assertIn("isolated sandbox, which does not work here", text)

    def test_an_uncovered_condition_starts_a_new_script(self):
        settled = Script()
        args = ["--llama", "gpu", "--task", "low-depth", "--threshold", "20", "--missing", "low", "--denominator", "all",
                "--vcf", "/data/a.vcf", "--non-interactive"]
        code, text = self.ask(settled, args)
        self.assertEqual(code, 0, text)
        self.assertIn("FORMAT/DP < 20)", json.dumps(settled.calls[0]))

    def test_batch_mode_lists_open_questions_and_writes_nothing(self):
        local = Script(ask={**SUMMARY, "questions": [{"question": "Which field?", "suggestion": "GT"}]})
        code, text = self.ask(local, ["--llama", "gpu", QUESTION, "--non-interactive"])
        self.assertEqual(code, 3)
        self.assertIn("Open question: Which field? Suggested: GT", text)
        self.assertFalse((self.home / "ai_buddy_scripts").exists())

    def test_everything_sent_stays_on_disk_when_the_work_stops(self):
        client = FakeClaude(Script(), stop_reason="refusal", content=[])
        code, text = self.ask(Script(), ["--llama", "cpu", QUESTION], [], client)
        self.assertEqual(code, 2)
        self.assertIn("Claude declined", text)
        folder = next((self.home / "ai_buddy_scripts").iterdir())
        self.assertEqual(sorted(path.name for path in folder.iterdir()), ["log.tsv", "reason.txt", "sent_to_claude.txt"])

    def test_one_question_is_one_budget_however_the_local_model_words_it(self):
        for goal in ("Share of missing calls", "Fraction of missing calls"):
            self.ask(Script(ask={**SUMMARY, "goal": goal}), ["--llama", "cpu", QUESTION], [""], FakeClaude(Script()))
        ledger = Ledger(self.home / ".ai_buddy/ledger.sqlite3")
        with ledger._connect() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT count(*) FROM requests")], [1])
            self.assertEqual(db.execute("SELECT count(*) FROM calls").fetchone()[0], 12)

    def test_check_what_can_fail_before_any_work(self):
        local = Script()
        self.assertEqual(self.ask(local, ["--llama", "gpu", QUESTION, "--vcf", "a.vcf"])[0], 2)
        code, text = self.ask(local, ["--llama", "cpu", "--writer", "claude", QUESTION])
        self.assertIn("Claude is not available", text)
        self.assertEqual(local.calls, [])
        bad = Script()
        bad.agent = lambda *_: {"wrong": 1}
        code, text = self.ask(bad, ["--llama", "gpu", QUESTION], ["no"] * 4)
        self.assertEqual(code, 3)
        self.assertIn("unusable reply twice", text)
        self.assertIn("No script was chosen", text)
        _, text = self.ask(Script(), ["--llama", "gpu", QUESTION], ["a.vcf", "'/a b.vcf'", "/a b.vcf"])
        self.assertIn("--vcf '/a b.vcf'", text)


@contextmanager
def _yield(value):
    yield value


def sandbox_works():
    try:
        newscript.check_sandbox()
    except AgentError:
        return False
    return True


@unittest.skipUnless(shutil.which("bwrap") and sandbox_works(), "requires bubblewrap with user namespaces")
class SandboxTests(unittest.TestCase):
    def test_real_sandbox_runs_the_script_and_hides_everything_else(self):
        result = newscript.run_example(DESIGN, CODE, SECOND["files"])
        self.assertEqual((result["status"], result["table"]), (0, SECOND["table"]))
        zipped = newscript.run_example(DESIGN, CODE, SECOND["files"], compressed=True)
        self.assertEqual(zipped["table"], SECOND["table"])
        with TemporaryDirectory() as tmp:
            secret = Path(tmp) / "secret"
            secret.write_text("private")
            for source in (f"open({str(secret)!r})", "open('example_vcf.vcf', 'a')",
                           "import socket\nsocket.create_connection(('192.0.2.1', 80), 5)"):
                with self.subTest(source=source):
                    result = newscript.run_example(DESIGN, source, SECOND["files"])
                    self.assertNotEqual(result["status"], 0)
                    self.assertIsNone(result["table"])

    def test_the_printed_job_runs_confined_and_describes_its_table(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data.vcf"
            data.write_text(SECOND["files"][0]["content"])
            work = newscript.Work(Path(tmp) / "scripts", say=lambda text: None)
            design = {**DESIGN, "assumptions": ["Only sample S01234"]}
            result = newscript.prepare(Script(design=design), {**SUMMARY, "answers": []}, None, work)
            newscript.commands(result, {"vcf": str(data)})
            text = (result["folder"] / "missing_per_sample.job.sh").read_text()
            line = next(line for line in text.splitlines() if line.startswith("exec bwrap"))
            done = subprocess.run(["bash", "-c", line], cwd=result["folder"], capture_output=True, text=True, timeout=30,
                                  env={**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual((result["folder"] / "missing_per_sample.tsv").read_text(), SECOND["table"])
            shared = (result["folder"] / "missing_per_sample.metadata.json").read_text()
            self.assertNotIn("S01234", shared)
            self.assertNotIn(tmp, shared)

    def test_the_printed_job_can_only_write_in_its_own_folder(self):
        with TemporaryDirectory() as tmp:
            folder, data = Path(tmp) / "work", Path(tmp) / "data.vcf"
            folder.mkdir()
            data.write_text("private")
            steps = ("import sys, socket\nopen('new', 'x').write(open(sys.argv[1]).read())\n"
                     "for act in (lambda: open(sys.argv[1], 'w'), lambda: open('/tmp/ai_buddy_test', 'x'),\n"
                     "            lambda: socket.create_connection(('192.0.2.1', 80), 5)):\n"
                     "    try:\n        act()\n    except OSError:\n        print('blocked')\n")
            command = newscript.CONFINE + shlex.join([sys.executable, "-I", "-c", steps, str(data)])
            done = subprocess.run(["bash", "-c", command], cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.stdout, "blocked\n" * 3, done.stderr)
            self.assertEqual(((folder / "new").read_text(), data.read_text()), ("private", "private"))
