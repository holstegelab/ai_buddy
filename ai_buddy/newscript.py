"""From an uncovered question to a script checked on invented data. Users run the result themselves."""

import ast
from datetime import datetime, timezone
import getpass
import gzip
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
from types import ModuleType
from shlex import join, quote

from .agents import AgentError, SKILLS
from .record import MISSING, table_problem
from .sandbox import SandboxError, _execute, _sandbox
from .spider import STREAM, Job, follow


ROUNDS = 3
QUESTION_ROUNDS = 5
_NAME = r"[a-z][a-z0-9_]{0,30}"
_SUFFIX = r"(?:\.[a-z0-9]{1,10}){1,2}"


# Privacy. The local model rewrites the question, then this filter removes what looks private.
# It cannot recognize every name, so the exact text is shown before it is sent.

_KEEP = re.compile(
    r"(?<![\w.])(?:T2T-CHM13\w*|rs\d+|GRCh\d+|ENS[GTP]\d+|N[MPCG]_\d+(?:\.\d+)?|1000G(?:enomes)?|HG00[1-7]|HG0\d{4}|NA\d{5}"
    r"|[cgmnpr]\.[\w*>+=-]+|[A-Z]\d{1,4}[A-Z*]|\d+(?:\.\d+)?[eE][+-]?\d+|\d+-?(?:kb|Mb|bp|x|X)"
    r"|chr\w{1,2}[-_]\d+(?:[-_][ACGT]+[-_][ACGT]+)?|(?:\d{1,2}|X|Y|MT?)[-_]\d+[-_][ACGT]+[-_][ACGT]+"
    r"|(?:ZNF|TMEM|LINC|KIAA|MIR|FAM|CCDC|ANKRD|LRRC|LOC|SNORD)[1-9]\d*[A-Z]*\d?|RP\d+-\w+|NKX\d-\d+|KRTAP\d+-\d+|(?:IG[HKL]|TR[ABDG])[VDJ]\d+-\d+|\w+-AS\d)(?!\w)")
_FILE = (r"(?:vcf|bcf|bam|cram|bed|bim|fam|tsv|csv|txt|xlsx?|ped|gz|parquet|rds|rdata|h5|h5ad|pgen|pvar|psam|"
         r"docx?|pdf|zip)")
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_PRIVATE = [
    ("an email address", r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    ("a path or link", r"(?:\b[a-z][a-z0-9]*://|~/|\.\./|(?<![\w/.])/(?=[\w.-]*[a-z]))[^\s,;'\")]*|\b[a-z]:\\\S*"
                       r"|(?=[\w./-]*[a-z]{3})(?=[\w./-]*[\d_])\b[\w.-]+(?:/[\w.-]+){2,}"),
    ("a file name", rf"\b[\w-]+(?:\.[\w-]+)*\.{_FILE}\b"),
    ("a date", r"(?<![\d.])(?:\d{4}([-/.])\d{1,2}\1\d{1,2}|\d{1,2}([-/._])\d{1,2}\2(?:\d{4}|\d\d))(?![\d.])"
               rf"|\b\d{{1,2}} {_MONTH}(?: \d{{4}})?\b"),
    ("a phone number", r"\+\d[\d ()-]{7,}\d"),
    ("a code after a word such as sample or patient",
     r"\b(?:samples?|patients?|persons?|participants?|individuals?|probands?|subjects?|id)[ _:#-]+"
     r"(?=[\w-]*\d)(?=[\w-]*[a-z]|\d{5}|0)[\w-]{3,}\b"),
    # Sample names usually join letters and several digits. Many gene names have up to three.
    ("a code that looks like a sample name",
     r"\b(?:[a-z]{1,6}[-_]?0\d+\w*|(?<![.,\d])0\d{2,}|(?=[a-z0-9]*[a-z])(?=[a-z0-9]*\d{4})[a-z0-9]+"
     r"|(?=[\w-]*[a-z])(?=[\w-]*\d[\w-]*\d)(?=[\w-]*\d{3}|[\w-]*\d[a-z]*[-_][a-z]*\d)[a-z0-9]+(?:[_-][a-z0-9]+)+)\b"),
    ("a long number", r"\b\d{7,}\b"),
]
_COMMON = set("""
    project data home share vcf root user users sample samples input inputs test path case cases control controls
    example invented demo tmp scratch genotype genotypes missing missingness call calls called variant variants
    carrier carriers depth coverage exome exomes genome genomes whole filtered phased merged joint final clean
    annotated imputed snps indels snv snvs cohort cohorts group groups male female males females all pass
    result results output analysis analyses frequency frequencies allele alleles position count counts chromosome
    autosomes public""".split())


def private_words(paths=(), labels=()) -> set[str]:
    """Names that this command already knows are local, such as parts of the input path."""
    words = {getpass.getuser(), socket.gethostname().split(".")[0]}
    for part in [*labels, *(part for path in paths for part in Path(path).parts)]:
        words.update((part, *re.split(r"[\W_]+", part)))
    return {word for word in words if len(word) >= 3 and word.casefold() not in _COMMON
            and not re.fullmatch(rf"chr\w{{1,2}}|{_FILE}|\d{{1,3}}|[\W_]+", word, re.I)}


def clean(value, words=frozenset(), removed: list | None = None):
    """Replace anything that looks private in every text of a request."""
    if isinstance(value, dict):
        return {key: clean(item, words, removed) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item, words, removed) for item in value]
    if len(value) > 1500:
        raise AgentError("One answer is too long to send. Shorten it to 1,500 characters.")

    def replace(kind):
        keep = [match.span() for match in _KEEP.finditer(value)]

        def one(match):
            text, before = match[0], value[max(0, match.start() - 60):match.start()]
            if kind in ("a code that looks like a sample name", "a long number") and any(
                    start <= match.start() and match.end() <= end for start, end in keep):
                return text
            # Public coordinates, such as chr19:44908684 or "chr19 from 44905791 to 44909393".
            if kind == "a long number" and (
                    re.search(r"\b(?:chr\w{1,2}|chromosome|position)\b", before, re.I)
                    or re.match(r" ?(?:bp|bases?|nt|kb|mb|reads)\b", value[match.end():], re.I)):
                return text
            if removed is not None and kind not in removed:
                removed.append(kind)
            return "[removed]"
        return one

    for word in sorted(words, key=len, reverse=True):
        pattern = r"[\W_]+".join(re.escape(part) for part in re.split(r"[\W_]+", word) if part)
        if pattern:
            value = re.sub(rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])", replace("a local name"), value, flags=re.I)
    for kind, pattern in _PRIVATE:
        value = re.sub(pattern, replace(kind), value, flags=re.I)
    return " ".join(value.split())


# Questions

def interview(team, material: dict, answer, existing: dict | None = None):
    """Ask in rounds until nothing is open. Return the name of an existing script or the agreed request."""
    answers = list(material.get("answers", []))
    for round_number in range(QUESTION_ROUNDS + 1):
        reply = team.reply("ask", {**material, "answers": answers, "existing_scripts": existing or {}})
        if existing and reply["existing"] in existing:
            return reply["existing"]
        questions = [q for q in reply["questions"] if q["question"].strip()][:5]
        if not questions:
            break
        if round_number == QUESTION_ROUNDS:
            raise AgentError("The request still has open questions after several rounds. "
                             "Start again with a narrower question.")
        answers.extend(answer(questions))
    request = {key: reply[key] for key in ("goal", "input", "unit", "output", "stated")}
    return {**request, "answers": answers}


# Checks that do not depend on a model

_ANY = None
_MODULES = {
    "__future__": {"annotations"},
    "argparse": {"ArgumentParser", "ArgumentTypeError", "ArgumentError", "Namespace", "HelpFormatter",
                 "RawDescriptionHelpFormatter", "RawTextHelpFormatter", "SUPPRESS", "ArgumentDefaultsHelpFormatter"},
    "bisect": _ANY, "collections": _ANY, "collections.abc": _ANY,
    "contextlib": {"contextmanager", "nullcontext", "closing", "suppress"}, "csv": _ANY,
    "dataclasses": {"dataclass", "field"}, "decimal": _ANY, "fractions": _ANY,
    "functools": {"lru_cache", "cache", "reduce", "partial"},
    "gzip": {"open", "BadGzipFile"}, "heapq": _ANY, "io": {"StringIO"}, "itertools": _ANY, "json": _ANY,
    "math": _ANY, "operator": {"itemgetter"}, "pathlib": {"Path"}, "re": _ANY, "statistics": _ANY,
    "string": {"ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits", "punctuation", "whitespace"},
    "sys": {"argv", "stdin", "stdout", "stderr", "exit", "maxsize", "float_info"}, "textwrap": _ANY,
    "typing": {"Any", "Callable", "Dict", "Generator", "IO", "Iterable", "Iterator", "List", "NamedTuple", "Optional", "Sequence",
               "Set", "TextIO", "Tuple", "Union"},
}
_BLOCKED_NAMES = {"eval", "exec", "compile", "globals", "locals", "vars", "getattr", "setattr", "delattr",
                  "breakpoint", "help"}
_BLOCKED_ATTRIBUTES = {"unlink", "rmdir", "rename", "touch", "mkdir", "chmod", "lchmod", "write_text",
                       "write_bytes", "symlink_to", "hardlink_to", "link_to", "glob", "rglob", "iterdir", "walk",
                       "expanduser", "modules", "raw", "buffer", "f_builtins", "f_globals", "f_locals", "f_back"}
_FIELDS = {"_asdict", "_replace", "_fields", "__name__"}


def forbidden(source: str) -> list[str]:
    """Refuse code that does more than read inputs and create a table. A second barrier: the user's job
    also runs with a read-only file system and without network, see commands()."""
    if not source.isascii() or len(source) > 40_000:
        return ["The script must be ASCII and at most 40,000 characters."]
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return [f"Python cannot read the script. {type(exc).__name__} on line {getattr(exc, 'lineno', '?')}."]
    found, modules, called = [], {}, set()

    def allowed(module, name):
        names = _MODULES[module]
        missing = object()
        value = getattr(importlib.import_module(module), name, missing)
        return value is not missing and (name in names if names is not None else not name.startswith("_")) and not isinstance(value, ModuleType)

    def opens(node):
        mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
        if any(k.arg in (None, "opener") for k in node.keywords) or any(isinstance(a, ast.Starred) for a in node.args):
            return False
        return mode is None or isinstance(mode, ast.Constant) and mode.value in ("r", "rt", "rb", "x", "xt", "xb")

    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.Import):
            for name in node.names:
                if name.name in _MODULES and "." not in name.name:
                    alias = name.asname or name.name
                    if modules.setdefault(alias, name.name) != name.name:
                        found.append(f"Line {node.lineno} gives two modules the name {alias}.")
    named = {id(node.value) for node in nodes if isinstance(node, ast.Attribute) and node.attr == "__name__"}
    for node in nodes:
        problem = None
        if isinstance(node, ast.Import):
            bad = [n.name for n in node.names if n.name not in _MODULES or "." in n.name]
            problem = bad and f"imports {', '.join(bad)}"
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in _MODULES:
                problem = f"imports from {node.module}"
            else:
                # An imported gzip.open would hide its mode from the check below.
                bad = [n.name for n in node.names if n.name == "*" or n.name == "open" or not allowed(node.module, n.name)]
                problem = bad and f"imports {', '.join(bad)} from {node.module}"
        elif isinstance(node, ast.Call):
            called.add(id(node.func))
            target = node.func
            if isinstance(target, ast.Name) and target.id == "open" or (
                    isinstance(target, ast.Attribute) and target.attr == "open"
                    and isinstance(target.value, ast.Name) and modules.get(target.value.id) == "gzip"):
                problem = not opens(node) and "opens a file without a literal mode of r, rt, rb, x or xt"
            elif isinstance(target, ast.Attribute) and target.attr == "replace" and (
                    len(node.args) < 2 or any(isinstance(item, ast.Starred) for item in node.args)):
                problem = "calls replace() without two plain texts, which could move a file"
            elif isinstance(target, ast.Name) and target.id == "type" and id(node) not in named:
                problem = "uses type() for more than type(x).__name__"
        elif isinstance(node, ast.MatchClass) and node.kwd_attrs:
            problem = "matches on attributes"
        elif isinstance(node, ast.Name) and (node.id in _BLOCKED_NAMES or node.id.startswith("__")
                                                 and node.id not in ("__name__", "__doc__")):
            problem = f"uses {node.id}"
        elif isinstance(node, ast.Attribute):
            module = modules.get(node.value.id) if isinstance(node.value, ast.Name) else None
            own = node.value.id in ("self", "cls") if isinstance(node.value, ast.Name) else (
                node.attr == "__init__" and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == "super")
            if module and not allowed(module, node.attr):
                problem = f"uses {module}.{node.attr}"
            elif node.attr in _BLOCKED_ATTRIBUTES or node.attr.startswith(("gi_", "cr_", "ag_", "tb_")) or (
                    node.attr.startswith("_") and node.attr not in _FIELDS
                    and not (own and (node.attr == "__init__" or not node.attr.startswith("__")))):
                problem = f"uses .{node.attr}"
            elif node.attr == "open" and module != "gzip":
                problem = "opens a file with .open() instead of open()"
        if problem:
            found.append(f"Line {node.lineno} {problem}.")
    bases = {id(node.value) for node in nodes if isinstance(node, ast.Attribute)}
    for node in nodes:
        if isinstance(node, ast.Name) and node.id in modules and id(node) not in bases:
            found.append(f"Line {node.lineno} uses the module {node.id} as a value.")
        if (isinstance(node, ast.Name) and node.id in ("open", "type") or isinstance(node, ast.Attribute)
                and node.attr in ("open", "replace")) and id(node) not in called:
            found.append(f"Line {node.lineno} passes on a function that can change files instead of calling it.")
    return found[:10]


def same_table(one: str, two: str) -> bool:
    """Compare cells. Allow 0.1% for rounding, so 33.33 equals 33.3333 but 1 never equals 2."""
    def cells(text):
        return [line.rstrip("\r").split("\t") for line in text.strip("\r\n").split("\n")]

    def equal(a, b):
        a, b = a.strip(), b.strip()
        if a == b:
            return True
        number = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?%?"
        if not re.fullmatch(number, a) or not re.fullmatch(number, b) or a.endswith("%") != b.endswith("%"):
            return False
        if re.fullmatch(r"[+-]?\d+%?", a) and re.fullmatch(r"[+-]?\d+%?", b):
            return int(a.rstrip("%")) == int(b.rstrip("%"))
        return math.isclose(float(a.rstrip("%")), float(b.rstrip("%")), rel_tol=1e-3)

    left, right = cells(one), cells(two)
    return (len(left) == len(right) and all(len(a) == len(b) for a, b in zip(left, right))
            and all(equal(x, y) for a, b in zip(left, right) for x, y in zip(a, b)))


def _example_problem(design: dict, example: dict) -> str | None:
    names = [item["name"] for item in design["inputs"]]
    if sorted(item["input"] for item in example["files"]) != sorted(names):
        return "Give exactly one example file for each input, using the input names."
    if any(not f["content"].isascii() or not 0 < len(f["content"]) <= 20_000 for f in example["files"]):
        return "Example files must be short plain ASCII text."
    table = example["table"]
    if not table.isascii() or not 0 < len(table.strip()) <= 900 or "\t" not in table.split("\n")[0] and len(
            design["columns"]) > 1:
        return "The expected table must be short, tab-separated ASCII text with a header line."
    if problem := table_problem(table.strip("\n").split("\n"), design["columns"]):
        return "The expected table does not follow the design. " + problem
    return None


def _fair_problem(design: dict) -> str | None:
    """The part of the FAIR principles that needs no judgement. The agents check the rest."""
    names = [column["name"] for column in design["columns"]]
    if len(set(names)) != len(names) or any(not re.fullmatch(_NAME, name) for name in names):
        return "Use unique snake_case names for the output columns."
    if any(not column["unit"].strip() or not column["meaning"].strip() for column in design["columns"]):
        return "Give each output column a unit, or 'none', and a meaning."
    if not 2 <= len({word.strip().casefold() for word in design["keywords"]} - {""}) <= 10:
        return "Give two to ten different keywords."
    if not design["summary"].strip() or not design["genome_build"].strip():
        return "Give a summary and a genome build, or 'not applicable'."
    # Without a chromosome, a start can also be the start of a histogram bin.
    located = {"chrom", "chr", "chromosome", "contig"} & set(names)
    for column in design["columns"] if located else ():
        if re.search(r"(?:^|_)(?:pos|position|start|end)$", column["name"]) and column["type"] == "integer":
            if not re.search(r"\b(?:[01]|zero|one)-based\b", column["unit"] + " " + column["meaning"], re.I):
                return f"Say in the unit of {column['name']} whether it is 0-based or 1-based."
            if design["genome_build"].strip().casefold() == "not applicable":
                return "The table has positions, so give the genome build."
    return None


def undocumented(source: str, design: dict) -> list[str]:
    """A colleague must be able to use the script from its own help text."""
    tree = ast.parse(source)
    found = [] if ast.get_docstring(tree) else ["The script has no docstring that says what it calculates."]
    helped = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument":
            text = next((k.value for k in node.keywords if k.arg == "help"), None)
            if isinstance(text, ast.Constant) and isinstance(text.value, str) and text.value.strip():
                helped.update(item.value for item in node.args if isinstance(item, ast.Constant))
    options = ["--" + item["name"].replace("_", "-") for item in design["inputs"] + design["settings"]] + ["--output"]
    return found + [f"Option {option} needs its own add_argument call with a plain help text."
                    for option in options if option not in helped]


def design_problem(design: dict) -> str | None:
    names = [item["name"] for item in design["inputs"] + design["settings"]]
    if not re.fullmatch(_NAME, design["name"]) or any(not re.fullmatch(_NAME, name) for name in names):
        return "Use short snake_case names for the script, inputs and settings."
    if len(set(names)) != len(names) or {"output", "help"} & set(names) or design["name"] == "record" or not 1 <= len(design["inputs"]) <= 6:
        return "Use one to six inputs, unique names, and neither 'output' nor 'help'. Do not call the script 'record'."
    if any(not re.fullmatch(_SUFFIX, item["suffix"]) for item in design["inputs"]):
        return "Give each input a file suffix such as .vcf or .tsv."
    if any(not re.fullmatch(r"[A-Za-z0-9_.,:+<>=-]{1,60}", item["value"]) for item in design["settings"]):
        return "Write each setting value as one short word or number."
    if not design["rules"] or not design["columns"]:
        return "List the rules and the output columns."
    return _fair_problem(design) or _example_problem(design, design["example"])


def arguments(design: dict, paths: dict[str, str], output: str) -> list[str]:
    command = ["python", "-I", "-B", f"{design['name']}.py"]
    for item in design["inputs"]:
        command += ["--" + item["name"].replace("_", "-"), paths[item["name"]]]
    # One word per setting keeps a negative number from being read as an option.
    command += [f"--{item['name'].replace('_', '-')}={item['value']}" for item in design["settings"]]
    return command + ["--output", output]


def run_example(design: dict, source: str, files: list[dict], *, compressed: bool = False) -> dict:
    """No network, no lab files, read-only inputs and strict limits. See runner.py."""
    names = {item["name"]: "example_" + item["name"] + (
        item["suffix"] if compressed else item["suffix"].removesuffix(".gz")) for item in design["inputs"]}
    script = f"{design['name']}.py"
    runtime = Path(sys.prefix) if (Path(sys.prefix) / "conda-meta").is_dir() else None
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / script).write_text(source, encoding="ascii")
        for item in files:
            data, path = item["content"].encode("ascii"), work / names[item["input"]]
            path.write_bytes(gzip.compress(data) if path.suffix == ".gz" else data)
        sandbox = _sandbox(work, runtime, (script, *names.values()))
        command = arguments(design, names, "result.tsv")
        if runtime is None:
            command[0] = "python3"
        return _execute([*sandbox, "result.tsv", *command], 60)


def check_sandbox():
    """Find out before the first question or paid call whether a script could be tested here."""
    design = {"name": "probe", "settings": [], "inputs": [{"name": "table", "suffix": ".tsv"}]}
    source = "import sys\nwith open(sys.argv[4], 'x') as out:\n    out.write('ok\\n')\n"
    try:
        works = run_example(design, source, [{"input": "table", "content": "x\n"}])["table"] == "ok\n"
    except (SandboxError, OSError):
        works = False
    if not works:
        raise AgentError("New scripts are tested in an isolated sandbox, which does not work here. "
                         "Check bubblewrap (bwrap) and start the assistant from the ai_buddy environment.")


def _serious(reply: dict, who: str) -> list[str]:
    return [f"{who}: {item['problem']} Evidence: {item['evidence']}" for item in reply["problems"] if item["serious"]]


# The work itself

class Work:
    """One private folder per attempt. Every step and every sent text is on disk before the next one starts."""

    def __init__(self, parent: Path, say=print):
        self.say = say
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
        self.folder = Path(tempfile.mkdtemp(prefix=f"unfinished-{self.stamp}-", dir=parent)).resolve()
        self.write("log.tsv", "time\tagent\tresult\n")

    def write(self, relative: str, text: str, mode: str = "w"):
        path = self.folder / relative
        path.parent.mkdir(exist_ok=True)
        with path.open(mode, encoding="utf-8") as handle:
            handle.write(text)

    def step(self, agent: str, result: str):
        result = " ".join(result.split())
        self.write("log.tsv", f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\t{agent}\t{result}\n", "a")
        self.say(f"  {agent}: {result}")

    def record(self, role: str, text: str):
        self.write("sent_to_claude.txt", f"=== {role} ===\n{text}\n\n", "a")

    def finish(self, name: str):
        self.folder = self.folder.rename(self.folder.with_name(
            self.folder.name.replace("unfinished", name, 1)))


def _design(team, request: dict, answer, work: Work):
    """Two agents must work out the same table before any code is written."""
    problems, previous = [], None
    for _ in range(ROUNDS):
        design = team.reply("design", {"request": request, "previous_design": previous, "problems": problems})
        if design["questions"]:
            work.step("Designer", "has another question")
            request = {**request, "answers": request["answers"] + answer(design["questions"][:5])}
            problems, previous = [], None
            continue
        previous = design
        if problem := design_problem(design):
            problems = [problem]
            work.step("Designer", "design incomplete, trying again")
            continue
        work.step("Designer", design["summary"])
        # The checker does not see the designer's table, so a shared result means two calculations.
        blind = {**design, "example": {"files": design["example"]["files"]}}
        del blind["questions"]
        expected = team.reply("expect", {"request": request, "design": blind})
        if problem := _example_problem(design, expected["second"]):
            # Only the checker can repair its own example.
            work.step("Biology checker", "example incomplete, trying again")
            expected = team.reply("expect", {"request": request, "design": blind, "previous_example": expected["second"],
                                             "problems": [problem]})
        problems = _serious(expected, "Biology check")
        if not same_table(expected["first_table"], design["example"]["table"]):
            problems.append("The designer and the biology checker calculated different tables for the same example. "
                            f"Designer:\n{design['example']['table']}\nChecker:\n{expected['first_table']}\n"
                            "Work it out again and make the unclear rule explicit.")
        if problem := _example_problem(design, expected["second"]):
            problems.append("The second example was unusable. " + problem)
        if not problems:
            work.step("Biology checker", "calculated the same expected result and added a harder example")
            return request, design, expected["second"]
        work.step("Biology checker", f"sent the design back with {len(problems)} problem(s)")
    raise AgentError("The agents could not agree on the expected result, so no script was written. "
                     "Last problem: " + (problems[0] if problems else "open questions") )


def _script(team, request: dict, design: dict, second: dict, work: Work):
    examples = [design["example"], second]
    problems, source = [], None
    for _ in range(ROUNDS):
        source = team.reply("write", {"request": request, "design": design, "previous_script": source,
                                      "problems": problems})["code"]
        work.step("Writer", f"wrote {len(source.splitlines())} lines")
        problems = ["Not allowed: " + item for item in forbidden(source)]
        problems = problems or undocumented(source, design)
        if problems:
            work.step("Safety and FAIR check", f"refused {len(problems)} thing(s) before running anything")
            continue
        tables = []
        for number, example in enumerate(examples, 1):
            try:
                # The harder example is compressed when the real input is.
                result = run_example(design, source, example["files"], compressed=number == 2)
            except SandboxError as exc:
                problems.append(f"Example {number}: {exc}.")
                continue
            tables.append(result["table"] or "")
            if problem := result["table"] and table_problem(tables[-1].strip("\n").split("\n"), design["columns"]):
                problems.append(f"Example {number}: {problem}")
            if result["status"] or not same_table(tables[-1], example["table"]):
                problems.append(f"Example {number}, exit status {result['status']}. Input: {json.dumps(example['files'])}\n"
                                f"Expected:\n{example['table']}\nGot:\n{tables[-1]}\nMessages:\n{result['log'][-1500:]}")
        if problems:
            work.step("Test run", f"{len(problems)} of 2 invented examples failed")
            continue
        work.step("Test run", "both invented examples gave the expected tables")
        material = {"request": request, "design": design, "script": source,
                    "tests": [{**example, "produced": table} for example, table in zip(examples, tables)]}
        biology, code = team.reply("biology", material), team.reply("code", material)
        problems = _serious(biology, "Biology check") + _serious(code, "Code check")
        work.step("Biology checker", f"{len(_serious(biology, ''))} serious problem(s)")
        work.step("Code checker", f"{len(_serious(code, ''))} serious problem(s)")
        if not problems:
            notes = [f"{p['problem']} {p['evidence']}" for p in biology["problems"] + code["problems"]]
            return source, tables, biology["limits"] + notes
    raise AgentError("The script did not pass its checks after "
                     f"{ROUNDS} attempts, so it is not offered. Last problem: {problems[0][:600]}")


def _about(request, design, limits, team) -> str:
    def items(values):
        return "\n".join(f"- {value}" for value in values) or "- None."

    return "\n\n".join([
        f"# {design['name']}", design["summary"],
        f"**Not reviewed by a person.** Written and checked by separate agents on {team.where}, "
        f"{datetime.now():%d %B %Y}. Tested on two invented examples only.",
        "## Question\n\n" + f"{request['goal']}\n\nOne output row stands for {request['unit']}",
        "## Your choices\n\n" + items(request["stated"] + request["answers"]),
        "## Rules\n\n" + items(design["rules"]),
        "## Settings\n\n" + items(f"`{s['name']}` = {s['value']}. {s['meaning']}" for s in design["settings"]),
        "## Output columns\n\n" + items(f"`{c['name']}` ({c['type']}, unit {c['unit']}): {c['meaning']}" for c in design["columns"]),
        f"A missing value is `{MISSING}`. Genome build: {design['genome_build']}.",
        "## Files that describe your result\n\n" + items((
            f"`{design['name']}.metadata.json` has the columns, units, settings, versions and checksums, without "
            "file paths. Read it before you share it, and set the licence and the contact yourself.",
            f"`{design['name']}.provenance.json` has your local paths. Keep it private.",
            "The table itself can hold sample names and keeps the access rules of the cohort.")),
        "## Assumptions\n\n" + items(design["assumptions"]),
        "## Before you interpret the result\n\n" + items(limits),
    ]) + "\n"


def _metadata(design, request, source, limits, team, words=frozenset()) -> dict:
    """A Frictionless Data Package, completed by record.py after a run. The list of the user's answers is left
    out, and the text goes through the same filter as a request to Claude, because colleagues may see it."""
    def text(value):
        return [text(item) for item in value] if isinstance(value, list) else clean(value[:1500], words)

    return {
        "$schema": "https://datapackage.org/profiles/2.0/datapackage.json",
        "name": design["name"].replace("_", "-"), "title": design["name"].replace("_", " ").capitalize(),
        "description": text(design["summary"]), "keywords": text(design["keywords"]), "version": "1.0.0",
        "resources": [{
            "name": design["name"].replace("_", "-"), "path": f"{design['name']}.tsv", "type": "table", "format": "tsv",
            "mediatype": "text/tab-separated-values", "encoding": "utf-8", "dialect": {"delimiter": "\t"},
            "schema": {"fields": [{"name": c["name"], "type": c["type"], "description": text(c["meaning"]), "unit": text(c["unit"])}
                                  for c in design["columns"]], "missingValues": [MISSING]}}],
        "ai_buddy": {
            "access": "Restricted. The table follows the access rules of the cohort. Ask the data owner.",
            "licence": "Not chosen yet", "contact": "Not filled in yet",
            "genome_build": text(design["genome_build"]), "unit_of_analysis": text(request["unit"]),
            "inputs": [{"name": i["name"], "format": i["suffix"], "description": text(i["description"])}
                       for i in design["inputs"]],
            "settings": [{**s, "meaning": text(s["meaning"])} for s in design["settings"]],
            "rules": text(design["rules"]), "assumptions": text(design["assumptions"]), "limits": text(limits),
            "script": {"name": f"{design['name']}.py",
                       "hash": "sha256:" + hashlib.sha256(source.encode("ascii")).hexdigest(),
                       "written_by": team.where, "written_on": f"{datetime.now():%Y-%m-%d}",
                       "skills": sorted({name for names in SKILLS.values() for name in names}),
                       "reviewed_by_a_person": False}},
    }


def prepare(team, request: dict, answer, work: Work, words=frozenset()) -> dict:
    """Design, test cases, code, a sandboxed run, then two separate reviews. Words are known local names."""
    work.write("request.json", json.dumps(request, indent=2) + "\n")
    request, design, second = _design(team, request, answer, work)
    source, tables, limits = _script(team, request, design, second, work)
    work.write(f"{design['name']}.py", source)
    work.write("metadata.json", json.dumps(_metadata(design, request, source, limits, team, words), indent=2,
                                           ensure_ascii=False) + "\n")
    work.write("record.py", Path(__file__).with_name("record.py").read_text(encoding="utf-8"))
    work.write("about.md", _about(request, design, limits, team))
    for number, (example, table) in enumerate(zip((design["example"], second), tables), 1):
        for item in example["files"]:
            suffix = next(i["suffix"] for i in design["inputs"] if i["name"] == item["input"]).removesuffix(".gz")
            work.write(f"example_{number}/{item['input']}{suffix}", item["content"])
        work.write(f"example_{number}/result.tsv", table)
    work.finish(design["name"])
    return {"design": design, "limits": limits, "folder": work.folder, "example": tables[0]}


# The script sees the real files read-only, writes only in its own folder and has no network.
# With exec, nothing after this line in the job file can run outside bwrap.
CONFINE = ('exec bwrap --die-with-parent --unshare-net --unshare-pid --unshare-ipc --unshare-uts --new-session '
           '--cap-drop ALL --ro-bind / / --tmpfs /run --dev /dev --proc /proc --bind "$PWD" "$PWD" --chdir "$PWD" -- ')


def commands(result: dict, paths: dict[str, str], job: Job = STREAM) -> str:
    """Save the job file in the private folder of the script. The paths are asked for after the agents have finished."""
    design, output = result["design"], f"{result['design']['name']}.tsv"
    for path in paths.values():
        if not path.startswith("/") or not path.isprintable():
            raise ValueError("Use absolute paths without control characters.")
    command = arguments(design, paths, output)
    command.insert(3, "record.py")
    missing = [path for path in paths.values() if path.startswith("/path/to/")]
    file = result["folder"] / f"{design['name']}.job.sh"
    file.write_text(job.script(design["name"], CONFINE + join(command)), encoding="utf-8")
    return "\n".join([
        *([f"First replace {' and '.join(missing)} in {file}"] if missing else []),
        "Run this to start the job.\n",
        "conda activate ai_buddy &&",
        f"cd {quote(str(result['folder']))} &&",
        f"sbatch {file.name}",
        f"\nResult — {output} in that folder, with these columns.",
        *(f"  {column['name']} ({column['unit']}): {column['meaning']}" for column in design["columns"]),
        f"{design['name']}.metadata.json describes the table for others. {design['name']}.provenance.json has your "
        "paths, so keep it private.",
        "The job can read your files but change nothing outside this folder.",
        follow(design["name"]), job.limits,
    ])


def default_folder() -> Path:
    return Path(os.environ.get("AI_BUDDY_SCRIPTS") or Path.home() / "ai_buddy_scripts")
