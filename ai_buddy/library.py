"""Read what is in the SNPs_buddy folder now, so a new script is usable as soon as it is there.

Options, defaults and resources come from the code of each script and the README. Nothing is run or imported.
A model may point to a script or to words of the question. It never supplies an option.
"""

import ast
from collections import Counter
from dataclasses import dataclass, field, replace
from math import log
import os
from pathlib import Path
import re
from shlex import join, quote, split
import sys

import yaml

from .catalog import COHORT, DEFAULT_REPO, NEEDS, CatalogError, git_read, remote_main
from .spider import IN_MEMORY, START, Job, follow


PAGE = "https://github.com/holstegelab/SNPs_buddy"
BY_SCRIPT = "set by the script"
CLUSTER = ("n", "mem_mb", "partition", "time_min")
# Import names that differ from the conda package.
PACKAGES = {"vcf": "pyvcf", "Bio": "biopython", "yaml": "pyyaml", "sklearn": "scikit-learn", "PIL": "pillow"}
_STOP = set("a about across all an and any are as at be between by can count data do each every file files find for "
            "from get give have how i if in is it list make many me my need of on or per please run "
            "script show than that the them there these this to use using vcf want we what where which who with".split())
_NOT_GENES = set("AD AF BAM BED CSV DNA DP GQ GT GWAS HWE ID IDS INDEL INDELS MAF PCA QC QUAL RNA SNP SNPS SNV SNVS "
                 "SV SVS TSV VCF WES WGS CADD CNV CNVS HRC LD LOF PASS PRS ROH VEP X Y".split())


_SYNONYMS = {"coverage": "depth", "covered": "depth", "dp": "depth", "af": "frequency", "snp": "variant",
             "snps": "variant", "snv": "variant", "snvs": "variant", "mutation": "variant", "mutations": "variant"}


NOT_REVIEWED = "NOT REVIEWED. Nobody checked this command. Try a small file first and compare the result with what you expect."
MORE = "Add --details for what the README says, job limits, conda setup and how to check the result."


@dataclass(frozen=True)
class Option:
    name: str
    flag: str = ""  # Empty for a Snakemake setting or a positional argument.
    off: str = ""  # Flag that turns a switch off
    required: bool = False
    ask: bool = False  # No default and no word in the README, so ask but allow an empty answer
    default: str | None = None
    help: str = ""
    choices: tuple[str, ...] = ()
    kind: str = ""  # int, float, path, output, switch, text or list
    many: str = ""  # append repeats the option, list puts all values after it
    count: int = 0  # Exact number of values, 0 for any
    hint: str = ""


@dataclass(frozen=True)
class Script:
    name: str
    path: Path
    title: str
    section: str = ""
    options: tuple[Option, ...] = ()
    one_of: tuple[tuple[str, ...], ...] = ()
    exclusive: tuple[tuple[str, ...], ...] = ()  # At most one of these
    readable: bool = True
    unseen: tuple[str, ...] = ()  # Reasons why a setting may be missing here
    prompts: tuple[str, ...] = ()  # Questions that the script asks by itself
    imports: frozenset[str] = frozenset()
    local: frozenset[Path] = frozenset()  # Files that belong to this script
    cluster: bool = False  # Every rule states its own Slurm resources
    threads: int = 0
    config: Path | None = None
    filters: tuple[str, ...] = ()
    examples: dict[str, str] = field(default_factory=dict)

    @property
    def workflow(self) -> bool:
        return self.path.suffix == ".smk" or self.path.name == "Snakefile"

    def option(self, name: str) -> Option | None:
        name = name.strip().lstrip("-").replace("-", "_")
        return next((item for item in self.options if item.name == name), None)

    def missing(self, values: dict) -> list[tuple[str, ...]]:
        """Each entry needs a value for one of its names."""
        single = [(item.name,) for item in self.options if item.required and item.name not in values
                  or item.count and item.name in values and len(values[item.name]) != item.count]
        return [names for names in self.one_of if not any(values.get(name, "no") != "no" for name in names)] + single


@dataclass(frozen=True)
class Catalog:
    """The scripts as they are in the folder at this moment."""

    repo: Path
    scripts: dict[str, Script]


# Reading the folder

def load_catalog(repo: Path = DEFAULT_REPO) -> Catalog:
    repo = repo.absolute()
    if not (scripts := read(repo)):
        raise CatalogError(f"There are no scripts in {repo}. Put SNPs_buddy there, or give its folder with --repo.")
    return Catalog(repo, scripts)


def sources(repo: Path):
    """Regular source files at the root and one level below it, excluding hidden and test directories."""
    for folder in [repo, *(p for p in sorted(repo.iterdir())
                            if not p.name.startswith((".", "_")) and p.name not in ("test", "tests")
                            and not p.is_symlink() and p.is_dir())]:
        for path in sorted(folder.iterdir()):
            if (path.suffix in (".smk", ".py", ".R", ".sh") or path.name == "Snakefile") and (
                    not path.name.startswith((".", "_", "test_")) and path.name.isprintable()
                    and not path.is_symlink() and path.is_file()):
                yield path


def source_text(path: Path) -> str:
    """Shell and R entries use only their introductory comments. Avoid reading embedded archives."""
    if path.suffix in (".sh", ".R"):
        with path.open("rb") as handle:
            return handle.read(8192).decode("utf-8", errors="replace")
    return path.read_text(encoding="utf-8")


def read(repo: Path) -> dict[str, Script]:
    """Every script in the folder and one level below it. A file that cannot be read is left out."""
    try:
        readme = (repo / "README.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        readme = ""
    sections = [text for level in (2, 3) for text in re.split(rf"(?m)^(?=#{{2,{level}}} )", readme)]
    scripts, parts = {}, set()
    try:
        paths = list(sources(repo))
    except OSError as exc:
        raise CatalogError(f"There are no scripts accessible in {repo}. Check the folder and permissions.") from exc
    for path in paths:
        name = str(path.relative_to(repo))
        try:
            code = source_text(path)
            script = (_workflow(repo, path, code) if path.suffix == ".smk" or path.name == "Snakefile"
                      else _program(path, code))
        except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
            script = Script("", path, "", readable=False)
        if script is None:
            continue
        if script.workflow:
            parts |= script.local
        section = _section(sections, name)
        heading = re.match(r"#+ (.+)", section)
        title = heading[1].strip() if heading else script.title or path.stem.replace("_", " ")
        scripts[name] = _with_readme(replace(script, name=name, title=_plain(title), section=section))
    return {name: script for name, script in scripts.items() if script.path not in parts}


def _section(sections: list[str], name: str) -> str:
    """The part of the README about this script. A link counts most, and a part about another script never counts."""
    found = []
    for text in sections:
        links = {link.removeprefix("./") for link in re.findall(r"\]\(([^)\s]+\.(?:smk|py|R|sh)|[^)\s]*Snakefile)\)", text)}
        others = len(links - {name})
        if name in links:
            own = bool(re.match(r"### (?!Usage|Use|Script|Command|Run|Example|How)", text))
            found.append((2 + own, -others, len(text), text))
        elif not links and re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w-])", text) and text.startswith("#"):
            found.append((1, 0, len(text), text))
    return max(found)[3] if found else ""


def _plain(text: str) -> str:
    text = " ".join("".join(char if char.isprintable() else " " for char in text).split())
    return text if len(text) <= 300 else text[:297] + "..."


def _literal(node, names) -> str | None:
    """A constant, or a name that the module sets to one. None means no value."""
    if node is None:
        return None
    if isinstance(node, ast.Name) and node.id in names:
        node = names[node.id]
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return BY_SCRIPT
    return None if value is None or value == [] else _plain(str(value))


def _comment(code: str) -> str:
    match = re.match(r"(?:#!.*\n|\s*\n)*((?:[ \t]*#(?!!)[^\n]*\n)+)", code)
    return re.sub(r"(?m)^\s*#+", "", match[1]).strip().split("\n\n")[0] if match else ""


def _assigned(tree) -> dict:
    return {node.targets[0].id: node.value for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}


def _imports(tree, *, start=False) -> set[str]:
    """With start, only what is imported before the script does anything. A plot library can be optional."""
    return {name.split(".")[0] for node in (tree.body if start else ast.walk(tree)) if isinstance(node, (ast.Import, ast.ImportFrom))
            for name in ([item.name for item in node.names] if isinstance(node, ast.Import) else [node.module or ""])}


def _called(node) -> str:
    return getattr(node.func, "attr", getattr(node.func, "id", ""))


def _program(path: Path, code: str) -> Script | None:
    if path.suffix != ".py":
        return Script("", path, _plain(_comment(code)), readable=False)
    tree = ast.parse(code)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    called = {_called(node) for node in calls}
    prompts = [node for node in calls if isinstance(node.func, ast.Name) and node.func.id == "input"]
    if not prompts and "parse_args" not in called and "parse_known_args" not in called and not re.search(
            r"__main__|sys\.argv|\bclick\b|\btyper\b", code):
        return None  # Other scripts import this file.
    names, imports = _assigned(tree), _imports(tree)
    trees, unseen = [tree], []
    for name in sorted(imports):
        # A script can define shared options in a file of its own.
        if (other := path.parent / f"{name}.py").is_file():
            shared = other.read_text(encoding="utf-8")
            part = ast.parse(shared)
            names = {**_assigned(part), **names}
            if "add_argument" in shared:
                trees.append(part)
    options, one_of, exclusive, readable, defaults = {}, [], [], "add_argument" in called or len(trees) > 1, {}
    title = (ast.get_docstring(tree) or "").split("\n\n")[0]
    for part in trees:
        groups = {}
        # A name such as "group" can be used again, so follow the order of the file.
        nodes = sorted((node for node in ast.walk(part) if isinstance(node, (ast.Assign, ast.Call))),
                       key=lambda node: (node.lineno, node.col_offset))
        for node in nodes:
            if isinstance(node, ast.Assign):
                if isinstance(node.value, ast.Call) and isinstance(node.targets[0], ast.Name):
                    groups.pop(node.targets[0].id, None)
                    if _called(node.value) == "add_mutually_exclusive_group":
                        needed = any(word.arg == "required" and getattr(word.value, "value", False)
                                     for word in node.value.keywords)
                        (one_of if needed else exclusive).append([])
                        groups[node.targets[0].id] = (one_of if needed else exclusive)[-1]
                continue
            words = {word.arg: word.value for word in node.keywords}
            function = _called(node)
            if function == "ArgumentParser" and not title and part is tree:
                title = _literal(words.get("description"), names) or ""
            if function == "set_defaults":
                defaults |= {name: _literal(value, names) for name, value in words.items()}
            if function in ("add_subparsers", "add_typer"):
                readable = False
            if function != "add_argument":
                continue
            flags = [_literal(item, names) for item in node.args]
            if not flags or BY_SCRIPT in flags or None in flags or None in words:
                readable = False
                continue
            option = _argument(flags, words, names)
            if option is None:
                continue
            if option.flag == option.off == "" and option.kind == "switch":
                unseen.append(f"ai_buddy cannot set {flags[-1]}.")
                continue
            options[option.name] = option
            group = groups.get(getattr(getattr(node.func, "value", None), "id", ""))
            if group is not None:
                group.append(option.name)
    options = {name: replace(item, default=defaults[name], required=False) if name in defaults else item
               for name, item in options.items()}
    local = {item.stem for item in path.parent.iterdir() if item.suffix == ".py" or item.is_dir()}
    asked = tuple(_literal(node.args[0], names) if node.args else BY_SCRIPT for node in prompts)
    return Script("", path, _plain(title or _comment(code)), options=tuple(options.values()),
                  one_of=tuple(tuple(group) for group in one_of if group),
                  exclusive=tuple(tuple(group) for group in (*one_of, *exclusive) if group),
                  readable=readable or bool(prompts) and "add_argument" not in called, unseen=tuple(unseen),
                  prompts=tuple(text for text in asked if text and text != BY_SCRIPT) or (("",) if prompts else ()),
                  imports=frozenset(_imports(tree, start=True) - set(sys.stdlib_module_names) - local - {""}), filters=_filters(code))


def _argument(flags: list[str], words: dict, names: dict) -> Option | None:
    """One add_argument call. None for help and version."""
    action = getattr(words.get("action"), "attr", getattr(words.get("action"), "id", None)) or _literal(words.get("action"), names) or ""
    if action in ("help", "version"):
        return None
    flag = max(flags, key=len) if flags[0].startswith("-") else ""
    name = _literal(words.get("dest"), names) or (flag or flags[0]).lstrip("-").replace("-", "_")
    text = _literal(words.get("help"), names) or ""
    if action in ("store_true", "store_false", "store_const", "BooleanOptionalAction"):
        on = _literal(words.get("default"), names) == "True" if "default" in words else action == "store_false"
        return Option(name, "" if action == "store_false" else flag,
                      off={"store_false": flag, "BooleanOptionalAction": "--no-" + flag.lstrip("-")}.get(action, ""),
                      default="yes" if on else "no", help="" if text == BY_SCRIPT else text, kind="switch")
    if action not in ("", "store", "append", "extend"):
        return Option(name, kind="switch")
    nargs = _literal(words.get("nargs"), names) or ""
    kind = {"int": "int", "float": "float", "Path": "path", "FileType": "path"}.get(
        getattr(words.get("type"), "id", getattr(words.get("type"), "attr", "")), "")
    choices = names.get(getattr(words.get("choices"), "id", ""), words.get("choices"))
    try:
        choices = tuple(map(str, ast.literal_eval(choices))) if choices is not None else ()
    except (ValueError, TypeError):
        choices = ()
    default = _literal(words.get("default"), names)
    text = re.sub(r"%\((\w+)\)s", lambda match: default or "" if match[1] == "default" else "", text).replace("%%", "%")
    return Option(name, flag, required=nargs not in ("?", "*") if not flag else _literal(words.get("required"), names) == "True",
                  default=default, help="" if text == BY_SCRIPT else text, choices=choices, kind=kind,
                  many="append" if action in ("append", "extend") and not nargs else
                       "list" if nargs in ("+", "*") or nargs.isdigit() else "",
                  count=int(nargs) if nargs.isdigit() else 0)


def _filters(code: str) -> tuple[str, ...]:
    """bcftools expressions. They change the result, and a README can forget them. A setting shows its name."""
    found = re.findall(r"""(?:--include|--exclude|\s-i|\s-e)[ =]+(['"])(.+?)\1""", code)
    found = [re.sub(r"\{(?:\w+\.)*(\w+)\}", r"\1", text) for _, text in found]
    return tuple(dict.fromkeys(_plain(text) for text in found if "{" not in text))[:5]


def _joined(path: Path, code: str, files: set) -> str:
    """The workflow with its included rule files, because their rules use its settings."""
    def include(match):
        part = path.parent / match[2]
        if part in files or len(files) > 30 or not part.is_file():
            return ""
        files.add(part)
        return "\n" + _joined(part, part.read_text(encoding="utf-8"), files) + "\n"
    return re.sub(r"""(?m)^include:\s*(['"])(.+?)\1.*$""", include, code)


def _inline(path: Path, code: str) -> str:
    """Put config.get(...) in the place of a call such as get_min_dp(config), whose function is in a file next to it."""
    for name in dict.fromkeys(re.findall(r"(?m)^(?:from|import)\s+(\w+)", code)):
        file = path.parent / f"{name}.py"
        if not file.is_file():
            continue
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, SyntaxError, ValueError):
            continue
        names = _assigned(tree)
        for function in tree.body:
            if not isinstance(function, ast.FunctionDef) or not function.args.args:
                continue
            found, config = {}, function.args.args[0].arg
            for node in ast.walk(function):
                get = isinstance(node, ast.Call) and _called(node) == "get" and node.args
                value = node.func.value if get and isinstance(node.func, ast.Attribute) else (
                    node.value if isinstance(node, ast.Subscript) else None)
                key = _literal(node.args[0] if get else getattr(node, "slice", None), {})
                if getattr(value, "id", "") != config or not re.fullmatch(r"[A-Za-z_]\w*", key or ""):
                    continue
                default = node.args[1] if get and len(node.args) > 1 else None
                # The default can be a second spelling of the same setting.
                while isinstance(default, ast.Call) and _called(default) == "get" and len(default.args) > 1:
                    default = default.args[1]
                default = names.get(getattr(default, "id", ""), default)
                text = f"config[{key!r}]" if not get else (
                    f"config.get({key!r}" + (f", {ast.unparse(default)}" if default else "") + ")")
                whole = isinstance(getattr(default, "value", None), int) and re.search(r"\bint\b", ast.unparse(function))
                found.setdefault(key, f"int({text})" if whole else text)
            if found:
                text = ", ".join(found.values())
                code = re.sub(rf"\b(?:{name}\.)?{function.name}\(\s*config\s*\)", lambda _: text, code)
    return code


def _workflow(repo: Path, path: Path, code: str) -> Script:
    doc = re.match(r"\s*(?:\"\"\"(.+?)\"\"\"|'''(.+?)''')", code, re.S)
    text = next((part for part in doc.groups() if part), "") if doc else _comment(code)
    unseen = []
    if re.search(r"(?m)^include:\s*[^'\"\s]|^\s*(?:module|use rule)\s", code):
        unseen.append("The workflow takes rules from another place, so it may need more settings.")
    files = set()
    code = _inline(path, re.sub(r"(?m)^\s*#.*$", "", _joined(path, code, files)))
    names = {match[1]: ast.parse(match[2], mode="eval").body
             for match in re.finditer(r"""(?m)^(\w+)\s*=\s*(["'][^"'\n]*["']|\d+(?:\.\d+)?)\s*$""", code)}
    options, ignored = {}, set()
    for match in re.finditer(r"""config\s*(?:\.get\s*\(|\[)\s*(['"])(\w+)\1|\{config\[(\w+)\]""", code):
        name, get = match[2] or match[3], ".get" in match[0]
        node, end = None, match.end()
        if get:
            call = _balanced(code, match.start() + match[0].index("("))
            end = match.start() + match[0].index("(") + len(call)
            try:
                node = next(iter(ast.parse("f" + call, mode="eval").body.args[1:]), None)
            except (SyntaxError, AttributeError):
                node = ast.Name("unknown")
        line = code[code.rfind("\n", 0, match.start()) + 1:match.start()]
        variable = re.fullmatch(r"\s*(\w+)\s*=\s*(?:int\()?", line)
        if variable and not re.search(rf"\b{variable[1]}\b", code[:match.start() - len(line)] + code[end:]):
            ignored.add(name)
            continue  # Read but never used, so setting it would do nothing.
        default, kind = _value(node, names)
        if re.match(r"\s*\]?\s*\.(?:split|strip|replace|upper)\b", code[end:]) or variable and re.search(
                rf"\b{variable[1]}\.(?:split|strip|replace|upper)\(", code):
            kind = "text"
        if re.search(r"\bint\(\s*$", line) and default != BY_SCRIPT:
            kind = "int"
        old = options.get(name, Option(name, required=not get))
        options[name] = replace(old, required=old.required and not get, default=old.default if default is None else default,
                                kind=old.kind or kind)
    config = None
    if match := re.search(r"""(?m)^configfile:\s*(['"])(.+?)\1""", code):
        # Snakemake looks in the folder where the command runs, so the command names the file in full.
        config = next((folder / match[2] for folder in (path.parent, repo, path.parent.parent) if (folder / match[2]).is_file()), None)
        try:
            data = yaml.safe_load(config.read_text(encoding="utf-8")) if config else {}
            for name, value in (data or {}).items():
                if name in ignored:
                    continue
                old = options.get(str(name), Option(str(name)))
                default, kind = _value(ast.Constant(value) if not isinstance(value, (dict, list)) else ast.parse(repr(value), mode="eval").body, {})
                example = isinstance(value, str) and re.match(r"/path/to\b|<.*>$", value)
                options[str(name)] = replace(old, required=bool(example), default=None if example else default,
                                             hint=value if example else "", kind=old.kind or kind)
        except (OSError, UnicodeError, AttributeError, SyntaxError, yaml.YAMLError):
            config = None
        if config is None:
            unseen.append(f"ai_buddy cannot read {match[2]}, which the workflow needs. Ask who wrote it for this file.")
    rules = re.split(r"(?m)^(?:rule|checkpoint)\s+\w*\s*:", code)[1:]
    active = [text for text in rules if re.search(r"(?m)^\s+(?:shell|run|script|wrapper|notebook)\s*:", text)]
    cluster = bool(active) and all(re.search(rf"\b{key}\s*=", text) for text in active for key in CLUSTER)
    threads = max((int(number) for number in re.findall(r"(?m)^\s+threads\s*:\s*(\d+)", code)), default=0)
    return Script("", path, _plain(text.strip().split("\n\n")[0]), options=tuple(options.values()), cluster=cluster,
                  threads=min(threads, 60), config=config, filters=_filters(code), unseen=tuple(unseen), local=frozenset(files))


def _value(node, names) -> tuple[str | None, str]:
    """Default and kind. Snakemake guesses types, so a list or a yes needs its own form in the command."""
    default = _literal(node, names)
    try:
        value = ast.literal_eval(names.get(getattr(node, "id", ""), node)) if node is not None else None
    except (ValueError, TypeError):
        return default, ""
    if isinstance(value, bool):
        return "yes" if value else "no", "switch"
    if isinstance(value, list) and all(isinstance(item, (str, int, float)) for item in value):
        return ",".join(map(str, value)), "list"
    if isinstance(value, (dict, list)):
        return BY_SCRIPT, "nested"
    return default, "text" if isinstance(value, str) else ""


def _balanced(code: str, start: int) -> str:
    level = 0
    for end in range(start, min(len(code), start + 2000)):
        level += {"(": 1, ")": -1}.get(code[end], 0)
        if level == 0:
            return code[start:end + 1]
    return "("


def _with_readme(script: Script) -> Script:
    """The README adds what the code cannot say, such as which settings are needed and what they look like."""
    hints, required, one_of = {}, set(), list(script.one_of)
    kind = ""
    for line in script.section.splitlines():
        if match := re.match(r"[#*\s]*(Required|Optional)\b[^`]*$", line, re.I):
            kind = match[1].lower()
        elif line.strip() and not line.startswith(("-", "* ", " ")):
            kind = ""
        elif line.startswith(("-", "* ")) and kind:
            found = []
            for text in re.findall(r"`([^`]+)`", line):
                match = re.fullmatch(r"(--)?([\w-]+)(?:[= ](.+))?", text)
                if match and (option := script.option(match[2])):
                    found.append(option.name)
                    hints.setdefault(option.name, match[3] or "")
            found = list(dict.fromkeys(found))
            if kind == "required" and script.workflow:
                if len(found) > 1 and re.search(r"\b(?:one of|either|or)\b", line):
                    one_of.append(tuple(found))
                else:
                    required.update(found)
    examples = {}
    for block in _blocks(script):
        try:
            words = split(block)
        except ValueError:
            continue
        for number, word in enumerate(words):
            name, equals, value = word.partition("=")
            if word.startswith("--") and not equals and number + 1 < len(words):
                value = words[number + 1]
            if (option := script.option(name)) and value and (script.workflow or word.startswith("--")):
                examples.setdefault(option.name, value)
    options = []
    for item in script.options:
        hint = hints.get(item.name) or examples.get(item.name, "")
        kind = item.kind
        if not item.choices and kind in ("", "path", "text") and re.fullmatch(
                r"out(?:put)?(?:_?(?:file|dir|path|prefix|name|vcf|bed|table|tsv|csv|plot))?|\w+_(?:output|prefix)", item.name):
            kind = "output"
        elif kind in ("", "text") and (hint.startswith("/") or re.search(r"(?:^|_)(?:vcf|bed|bam|fasta|path|file|dir)$", item.name)):
            kind = "path"
        needed = item.required or item.name in required
        needed = needed and not any(item.name in names for names in one_of)
        if script.workflow and not kind and re.search(r"[a-z]", hint):
            kind = "text"
        unclear = script.workflow and item.default is None and item.name not in hints and not needed
        options.append(replace(item, kind=kind, hint=hint or item.hint, required=needed,
                               ask=unclear and not any(item.name in names for names in one_of)))
    return replace(script, options=tuple(options), one_of=tuple(one_of), exclusive=(*script.exclusive, *one_of), examples=examples)


def _blocks(script: Script) -> list[str]:
    """The commands in the README that run this script."""
    blocks = re.findall(r"```\w*\n(.*?)```", script.section, re.S)
    return [block.strip() for block in blocks if script.path.name in block]


# Matching a question

def _stems(text: str) -> Counter:
    text = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", text)
    words = [_SYNONYMS.get(word, word) for word in re.findall(r"[a-z0-9]+", text.casefold().replace("_", " "))]
    return Counter(word.removesuffix("s")[:6] for word in words if len(word) > 1 and word not in _STOP)


def rank(scripts: dict[str, Script], question: str, *, strong=False) -> list[tuple[float, str]]:
    """Compare words. Rare words and words in the name or title count more. Strong needs two of the latter."""
    texts = {name: (_stems(f"{Path(name).stem} {script.title}"), _stems(" ".join(item.name for item in script.options)),
                    _stems(re.sub(r"```.*?```", "", script.section, flags=re.S) + " ".join(item.help for item in script.options)))
             for name, script in scripts.items()}
    result = []
    for name, parts in texts.items():
        script = scripts[name]
        score, main, hits = 0.0, 0, 0
        for word in _stems(question):
            weight = max((weight for weight, part in zip((3, 2, 1), parts) if word in part), default=0)
            if weight:
                share = sum(any(word in part for part in other) for other in texts.values())
                score += weight * log(1 + len(texts) / share)
                main, hits = main + (weight == 3), hits + 1
        if hits and _gene(script, question):
            # A usable gene symbol counts like a unique title word as the folder grows.
            score += 3 * log(1 + len(texts))
        if main > 1 or not strong and hits and (main or hits > 1):
            result.append((round(score, 3), name))
    return sorted(result, key=lambda item: (-item[0], item[1]))


def _gene(script: Script, question: str) -> tuple[str, str] | None:
    """A gene in capitals and the setting that takes it."""
    genes = set(re.findall(r"(?<![\w/.-])[A-Z][A-Z0-9-]{1,14}(?![\w/-])", question)) - _NOT_GENES
    names = ("gene", "genes", "gene_name", "gene_symbol", "gene_list")
    option = next((item for item in script.options if item.name in names and item.kind != "path"), None)
    return (option.name, genes.pop()) if option and len(genes) == 1 else None


def beyond(script: Script, question: str) -> bool:
    """The question names a setting that the guided questions do not have, such as a region."""
    guided = set(NEEDS[COHORT])
    words = _stems(question)
    return any(set(words) & set(_stems(f"{item.name} {Path(item.hint).stem if '/' in item.hint else ''} "
                                       f"{Path(item.hint).suffix}")) - {"value", "thresh", "missin"}
               for item in script.options if item.name not in guided)


def guided(script: Script) -> bool:
    """The script still has what the guided questions fill in, and needs nothing else."""
    names = NEEDS.get(script.name, ())
    return bool(names) and script.readable and all(map(script.option, names)) and not any(
        item.required and item.name not in names for item in script.options)


def untouched(script: Script) -> str:
    """Settings that the guided questions leave as they are, so that a new one is noticed."""
    names = [item.name for item in script.options if item.name not in NEEDS[script.name]]
    return (f"Not changed by these questions — {', '.join(names)}. To set one, use --script {script.name}." if names else "")


def about(script: Script) -> dict:
    """What the local model sees of one script. All of it is public text from SNPs_buddy."""
    text = re.sub(r"```.*?```", "", script.section, flags=re.S)
    return {"does": script.title, "text": " ".join(text.split())[:250], "settings": [item.name for item in script.options][:25]}


def suggest(script: Script, question: str, proposed=()) -> dict[str, str]:
    """Settings that stand in the question itself. The user sees them before they are used."""
    values = {}
    for name, value in (*re.findall(r"([\w-]+)=(\S*[^\s.,;?!)])", question), *proposed):
        option = script.option(name)
        # A model may only point to words that the user wrote.
        if option and option.kind != "switch" and not option.many and re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", question):
            try:
                values.setdefault(option.name, check(script, option, value))
            except ValueError:
                continue
    if (found := _gene(script, question)) and found[0] not in values:
        values[found[0]] = found[1]
    for names in script.exclusive:
        given = [name for name in names if name in values]
        for name in given[1:]:
            del values[name]
    return values


# Settings

def check(script: Script, option: Option, value: str) -> str:
    """Compare with what the script accepts. Snakemake puts settings unquoted in its own shell commands."""
    value = value.strip()
    if not value or not value.isprintable():
        raise ValueError(f"Give a value for {option.name}.")
    if option.kind == "nested":
        raise ValueError(f"{option.name} has several parts, so it can only be changed in the config file.")
    if option.choices and value not in option.choices:
        raise ValueError(f"{option.name} can be {', '.join(option.choices)}.")
    if option.kind in ("int", "float"):
        try:
            {"int": int, "float": float}[option.kind](value)
        except ValueError:
            raise ValueError(f"{option.name} has to be a {'whole ' * (option.kind == 'int')}number.") from None
    if option.kind == "switch" and value not in ("yes", "no"):
        raise ValueError(f"Answer yes or no for {option.name}.")
    if option.kind == "output" and value.startswith("~"):
        try:
            value = str(Path(value).expanduser())
        except RuntimeError:
            raise ValueError(f"Give the full output path for {option.name}.") from None
    label, equals, file = value.partition("=") if option.name == "cohort" else ("", "", value)
    if not file.startswith("/") and option.kind not in ("output", "switch", "int", "float") and not option.choices and (
            option.kind == "path" or re.search(r"^(?:~|\.\.?)/|\.(?:vcf|bcf|bed|bam|cram|tsv|csv|txt|ped|fam|fa|fasta)(?:\.gz)?$", file)):
        path = Path(file).expanduser()
        if not path.exists():
            raise ValueError(f"Give the full path for {option.name}, starting with /. In its folder, realpath prints it.")
        value = label + equals + str(path.absolute())
    if script.workflow and (re.fullmatch(r"0\d+", value) or option.kind == "text" and _number(value)):
        raise ValueError(f"Snakemake reads {value} as a number, and this workflow needs it as text for {option.name}. "
                         "Ask who wrote the workflow how to give such a name.")
    if script.workflow and not re.fullmatch(r"[\w./:,+@%=-]+", value, re.ASCII):
        raise ValueError(f"This workflow cannot handle spaces or special characters in {option.name}. "
                         "Use another name, or a link without them.")
    if value.startswith("-") and option.kind not in ("int", "float"):
        raise ValueError(f"{option.name} cannot start with a dash.")
    return value


def _number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def assign(script: Script, text: str, values: dict, *, more=False) -> dict:
    """Apply one name=value. Unknown names stop here, because the script would ignore or refuse them.

    A repeated option gets its new value instead of the old one, unless more is set or the text says name+=value.
    """
    name, equals, value = text.partition("=")
    more, name = more or name.endswith("+"), name.removesuffix("+")
    option = script.option(name)
    if not equals or option is None:
        known = ", ".join(item.name for item in script.options) or "none"
        raise ValueError(f"Use name=value. The settings of {script.name} are {known}.")
    if option.many:
        try:
            parts = split(value) if option.many == "list" else [value]
        except ValueError:
            raise ValueError(f"A quote is not closed in {option.name}.") from None
        value = [check(script, option, part) for part in parts or [""]]
        if more:
            value = [*values.get(option.name, ()), *value]
    else:
        value = check(script, option, value)
    if value != "no":
        values = {key: old for key, old in values.items()
                  if old == "no" or not any({option.name, key} <= set(names) and key != option.name for names in script.exclusive)}
    values = {**values, option.name: value}
    _keeps_inputs(script, values, defaults=False)
    return values


def inputs(script: Script, values: dict) -> list[str]:
    """The files that the script reads, as far as a full path shows it."""
    paths = []
    for item in script.options:
        if item.kind == "output":
            continue
        given = values.get(item.name, "")
        for part in [given] if isinstance(given, str) else given:
            path = part.partition("=")[2] if item.name == "cohort" else part
            if path.startswith("/"):
                paths.append(path)
    return paths


def _keeps_inputs(script: Script, values: dict, *, defaults=True) -> list[str]:
    """A script opens its result for writing before it reads, so the same path would empty the input."""
    read = inputs(script, values)
    outputs = []
    for item in script.options:
        if item.kind != "output":
            continue
        given = values.get(item.name, item.default if defaults else None)
        if not given or given == BY_SCRIPT:
            continue
        for path in [given] if isinstance(given, str) else given:
            result = os.path.expanduser(path)
            if (os.path.realpath(result) in map(os.path.realpath, read)
                    or not os.path.isabs(result) and os.path.basename(result) in map(os.path.basename, read)):
                raise ValueError(f"{item.name}={result} is also a file that the script reads, and would be overwritten. "
                                 "Choose another name for the result.")
            if os.path.lexists(result):
                raise ValueError(f"{result} is already there and would be overwritten. Choose another name for the result, "
                                 "or move the old file first.")
            outputs.append(result)
    return outputs


def _output_guard(outputs: list[str]) -> str:
    """Recheck in the job directory after any wait in the queue, including dangling links."""
    return "".join(f"test ! -e {quote(path)} && test ! -L {quote(path)} && " for path in outputs)


def unused(script: Script, question: str, values: dict) -> list[str]:
    """Numbers in the question that would have no effect."""
    settings = [str(values.get(item.name, item.default)) for item in script.options]
    used = set(re.findall(r"\d+(?:\.\d+)?", " ".join([*settings, *script.filters])))
    numbers = re.findall(r"(?<![\w./:-])(\d+(?:\.\d+)?)(%?)(?![\w:-]|\.\d)", question)
    return [number + percent for number, percent in numbers if number not in used]


def describe(script: Script, values: dict, asked: dict, *, details: bool = False) -> str:
    lines = [f"\n{script.name} — {script.title}"]
    if details:
        lines += [f"  {line}" for line in _part(script, r"Behaviou?rs?")[:4]]
    lines += [f"  Filter in the script — {text}" for text in script.filters]
    if script.options:
        lines.append("Settings")
    needed = {name for names in script.missing(values) for name in names}
    for item in script.options:
        value = values.get(item.name)
        if value is not None:
            shown = ", ".join(value) if isinstance(value, list) else value
            note = " (from your question)" if asked.get(item.name) == value else ""
        elif item.name in needed:
            either = next((names for names in script.one_of if item.name in names), None)
            shown, note = "needed", f" ({' or '.join(either)})" if either else ""
        elif item.ask:
            shown, note = "not set", ""
        elif item.default is not None:
            shown, note = item.default, " (default)" if item.default != BY_SCRIPT else ""
        else:
            shown, note = "not used", ""
        lines.append(f"  {item.name} = {shown}{note}" + (f" — {item.help}" if item.help else ""))
        if value and item.name in ("gene", "genes", "gene_name", "gene_symbol") and str(value).islower():
            lines.append("    Gene names are usually written in capitals. The script may find nothing with small letters.")
    return "\n".join([*lines, *(f"  {text}" for text in script.unseen)])


def _part(script: Script, heading: str) -> list[str]:
    """The bullets below a line such as 'Behavior:' in the README."""
    match = re.search(rf"(?m)^[#*\s]*{heading}\b[^\n`]*(?:`[^`\n]*`)?:?\**:?\s*\n+((?:[-*] .*\n?|  .*\n?)+)", script.section)
    return [_plain(line) for line in match[1].splitlines() if line.strip()] if match else []


def _outputs(script: Script, values: dict) -> tuple[str, list[str]]:
    """The README can list the files for the default settings and for a changed one, each with its own first line."""
    lists = re.findall(r"(?m)^([^\s#`*-][^\n]*)\n\s*?\n((?:[-*] .*\n?|  .*\n?)+)", script.section)
    changed = [item.name for item in script.options if values.get(item.name, item.default) != item.default]
    named = [part for part in lists if any(f"`{name}=" in part[0] for name in changed)]
    if not named and (lines := _part(script, r"Outputs?")):
        return "", lines
    named = named or [part for part in lists if re.search(r"\b(?:produces?|creates?|writes?)\b.*\bfollowing\b", part[0])]
    return (_plain(named[0][0]), [_plain(line) for line in named[0][1].splitlines() if line.strip()]) if named else ("", [])


# Commands

def environment(repo: Path, script: Script) -> tuple[str, Path | None, list[str]]:
    """The environment file with Snakemake, or with the most of what a program imports."""
    found = []
    needs = {"snakemake"} if script.workflow else {PACKAGES.get(name, name).casefold() for name in script.imports}
    for path in sorted((repo / "envs").glob("*.y*ml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            packages = {re.split(r"[=<>! ]", item.split("::")[-1])[0].casefold()
                        for entry in data["dependencies"] for item in (entry.get("pip", []) if isinstance(entry, dict) else [entry])}
            if re.fullmatch(r"[\w.-]+", data["name"]):
                found.append((sorted(needs - packages), len(found), data["name"], path))
        except (OSError, UnicodeError, yaml.YAMLError, KeyError, TypeError, AttributeError):
            continue
    if not found:
        return "", None, sorted(needs)
    missing, _, name, path = min(found, key=lambda item: (len(item[0]), item[1]))
    return name, path, missing


def command(repo: Path, script: Script, values: dict, job: Job | None, *, setup=(), result=(), warnings=(), notes=(),
            details: bool = False) -> str:
    """One command to paste. The option names come from the script and the form from the SNPs_buddy README.

    What can change a conclusion comes before the command. What only helps to run it is for details.
    The guided questions add their own setup lines, warnings and text about the result.
    """
    job = job or IN_MEMORY
    name, file, missing = environment(repo, script)
    activate = [f"conda activate {name} &&"] if name else []
    if not script.readable:
        return _example(repo, script, activate, job)
    guard = _output_guard(_keeps_inputs(script, values))
    if script.threads > job.cores:
        job = job.change(cores=script.threads)
    if script.workflow:
        cluster = " ".join(("sbatch -n {resources.n} --mem {resources.mem_mb} -p {resources.partition} "
                            "-t {resources.time_min}" if script.cluster else f"sbatch {job.flags}").split())
        settings = " ".join(quote(f"{key}={_typed(script.option(key), value)}") for key, value in values.items())
        run = " \\\n  ".join(["snakemake --jobs 20", f'--cluster "{cluster}"', "--rerun-incomplete",
                              "--conda-frontend conda", "--keep-going", "--use-conda",
                              f"--snakefile {quote(str(script.path))}",
                              *([f"--configfile {quote(str(script.config))}"] if script.config else []),
                              *([f"--config {settings}"] if settings else [])])
        after = ["Keep the terminal open until Snakemake has finished. The first run in a folder takes longer."]
        extra = ["Add -n at the end to see the planned steps without starting them. The first run in a folder also builds the "
                 "conda environment.", *([] if script.cluster else [job.limits + " This holds for each step."])]
    else:
        words = ["python", str(script.path)]
        # An option that takes a list would swallow a positional value after it.
        for option in sorted(script.options, key=lambda item: bool(item.flag or item.off)):
            value = values.get(option.name)
            if value is None:
                continue
            each = value if isinstance(value, list) else [value]
            if option.kind == "switch":
                words += [flag] if value != option.default and (flag := option.flag if value == "yes" else option.off) else []
            elif option.many == "append":
                words += [part for one in each for part in (option.flag, one)]
            elif option.flag and len(each) == 1:
                words += [f"{option.flag}={each[0]}"] if each[0].startswith("-") else [option.flag, *each]
            else:
                words += [*([option.flag] if option.flag else []), *each]
        stem = re.sub(r"\W+", "_", script.path.stem, flags=re.ASCII)
        if script.prompts:
            run = f"srun {job.flags} --pty {join(words)}"
            after = ["The script asks its own questions" + (" — " + " / ".join(script.prompts) if any(script.prompts) else "")
                     + ". Keep the terminal open until it has finished."]
        else:
            run, after = job.wrap(stem, words, guard=guard), [follow(stem)]
            guard = ""
        extra = [job.limits]
    run = guard + run
    if missing:
        warnings = [*warnings, f"{', '.join(missing)} is not listed in {file.name if file else 'any environment file'}, so the "
                    "script may stop at the start. Ask who wrote it which environment it needs."]
    result, about = [NOT_REVIEWED, *(f"- {text}" for text in warnings), "", START, "", *setup, *activate, run, ""], result
    if about:
        result += about
    elif (found := _outputs(script, values))[1]:
        intro, outputs = found
        # A setting with a default follows the general text. Only a needed one, such as a gene, makes it an example.
        other = [f"{name}={value}" for name, value in script.examples.items()
                 if name not in values and script.option(name).default is None and any(value in line for line in outputs)]
        result += [f"Result, as the README shows it for {' '.join(other)}" if other else "Result",
                   *([f"  {_filled(script, values, intro)}"] if intro else []),
                   *(f"  {_filled(script, values, line)}" for line in outputs)]
    result += after
    if file:
        extra.append(f"If conda does not know {name}, create it once with conda env create -f {quote(str(file))}")
    result += [*notes, *(extra if details else [MORE])]
    return "\n".join(result)


def _typed(option: Option, value: str) -> str:
    """Snakemake reads True as yes or no, and a list only in brackets."""
    if option.kind == "switch":
        return "True" if value == "yes" else "False"
    return "[" + ",".join(f'"{part}"' for part in value.split(",")) + "]" if option.kind == "list" else value


def _filled(script: Script, values: dict, line: str) -> str:
    """The README describes its own example. Put the chosen value in place of the example value."""
    for name, example in script.examples.items():
        value = values.get(name)
        if isinstance(value, str) and "/" not in example and len(example) > 1:
            line = re.sub(rf"(?<![A-Za-z0-9]){re.escape(example)}(?![A-Za-z0-9])", lambda _: value, line)
    return line


def _example(repo: Path, script: Script, activate: list[str], job: Job) -> str:
    blocks = _blocks(script)
    if not blocks:
        return (f"ai_buddy cannot read the options of {script.path}, and the SNPs_buddy README has no example for it. "
                "Ask who wrote it how to run it.")
    return "\n".join([
        "NOT REVIEWED. Nobody checked this command.",
        "ai_buddy cannot read the options of this script. This is the example from the SNPs_buddy README. "
        "Replace its values with yours. The first line starts a session on a compute node. The example runs in the "
        "SNPs_buddy folder, so give full paths, also for the result.", "",
        f"srun {job.flags} --pty bash", "", f"cd {quote(str(repo))} &&", *activate, blocks[-1]])


def behind(repo: Path) -> str:
    """Compare with the public main branch. Only its commit number is requested, and nothing about the user is sent."""
    try:
        origin = git_read(repo, "config", "--local", "--get", "remote.origin.url").strip()
        if not re.search(r"github\.com[:/]holstegelab/SNPs_buddy(?:\.git)?/?$", origin, re.I):
            return ""
        newest = remote_main(PAGE + ".git")
        if not newest or git_read(repo, "rev-parse", "HEAD").strip() == newest:
            return ""
    except CatalogError:
        return ""
    try:
        git_read(repo, "merge-base", "--is-ancestor", newest, "HEAD")
        return ""
    except CatalogError:
        return ("GitHub has newer SNPs_buddy scripts than your folder. To get them, run\n"
                f"  git -C {quote(str(repo))} pull")
