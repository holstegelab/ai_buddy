"""Ask for choices that affect the result. Only users run the displayed steps."""

import argparse
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from glob import glob
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
from time import perf_counter, sleep

from .agents import AgentError, ClaudeTeam, LocalTeam
from .budget import Ledger
from . import carriers, library, newscript, samples
from .catalog import COHORT, CatalogError, DEFAULT_REPO, PILOT
from .client import hosted_client
from .library import Catalog, load_catalog
from .llama import AGENT_CONTEXT, CONTEXT, LlamaError, QuestionError, llama_session
from .pilot import DepthRequest, check_cohorts, recommend, recommend_cohort
from .scope import cohort_conflict, depth_conflict, unused_cohort, unused_depth
from .spider import IN_MEMORY, PARTITIONS, STREAM, Job


@dataclass(frozen=True)
class Guided:
    """One calculation with guided questions. Everything that is specific to it is here and in its function below."""

    script: str
    scope: str  # For a model that compares it with a question
    plain: str  # For the person at the screen
    choices: tuple[str, ...]  # The options that belong to it, in the order they are asked
    job: Job


GUIDED = {
    "low-depth": Guided(
        PILOT,
        "Whole multi-sample VCF, one row per record, count and percentage with FORMAT/DP "
        "strictly below a threshold, no other filters or sample subsets",
        "For each site in your VCF, count the samples with low read depth and give their percentage.\n"
        "The whole file and all samples are used, without other filters.",
        ("vcf", "threshold", "missing", "denominator", "empty"), STREAM),
    "cohort-af": Guided(
        COHORT,
        "Filtered VCF and one sample list per group. The table has one row per SNP allele with the allele "
        "frequency and missingness per group, and an odds ratio and Fisher p-value per pair of groups",
        "Compare allele frequencies between groups of samples. For each SNP allele you get the frequency and the\n"
        "percentage of missing samples per group, and an odds ratio and p-value for each pair of groups.\n"
        "You need a VCF that is already filtered and one list of samples per group.",
        ("vcf", "cohort", "sample_column", "header", "min_dp"), IN_MEMORY),
}
SCRIPTS = {task: guided.script for task, guided in GUIDED.items()}


@dataclass(frozen=True)
class Choice:
    """One question. The answers are the values of its option, or the lowest whole number."""

    text: str
    help: str  # Shown after "I don't know". The invented depths 8, 10 and missing are the same as in the README.
    answers: tuple[str, ...] | int | None = None
    spoken: tuple[str, ...] = ()  # At a prompt, a yes or no instead of the two words of the option


CHOICES = {
    "vcf": Choice("What is the path of your VCF?",
                  "The path of your VCF. In its folder, realpath my.vcf.gz prints it. The Tab key completes a name."),
    "threshold": Choice(
        "Below how many reads is the depth too low? For example, 10 means 0 to 9 reads.",
        "A sample counts as low when it has fewer reads than this number. There is no value that is right for "
        "every dataset. The examples use 10. Ask whoever made the VCF which depth they trust.", 1),
    "missing": Choice(
        "Some samples have no depth at a site. Do they count as low?\n"
        "  no is what the existing script does. yes needs a new script.",
        "For depths 8, 10 and missing, and 10 as the limit, one sample is low with no and two with yes. "
        "A sample without a depth was often not measured at that site.", ("ignore", "low"), ("no", "yes")),
    "denominator": Choice(
        "Divide by all samples, or only by the samples with a depth (observed)?\n"
        "  With depths 8, 10 and missing, and 10 as the limit, all gives 1 of 3 (33%) and observed gives 1 of 2 (50%).\n"
        "  all is what the existing script does. observed needs a new script.",
        "all also counts the samples without a depth in the total, so many missing depths make the percentage "
        "smaller. observed leaves them out of the total.", ("all", "observed")),
    "empty": Choice(
        "What should the table show for a site where no sample has a depth? NA, leave the row out (skip), or 0% (zero)?",
        "At some sites no sample has a depth, so a percentage does not exist. NA keeps the row and says so, "
        "skip leaves the row out, zero writes 0, which looks like good coverage.", ("NA", "skip", "zero")),
    "cohort": Choice(
        "Give the first group as NAME=PATH, such as Cases=/path/to/cases.tsv.",
        "One file per group, with one sample per line. Give the name you want in the result, an equals sign "
        "and the path, such as Cases=/path/to/cases.tsv."),
    "sample_column": Choice(
        "Which column of the sample lists has the sample names? Count from 1.",
        "Look at the first line of your file with head -n 1. Count the columns from the left until "
        "the one with the names that are also in the VCF.", 1),
    "header": Choice(
        "Does the first line of every sample list hold column names?",
        "Answer yes if the first line holds column names and no if it already holds a sample.", ("yes", "no")),
    "min_dp": Choice(
        "How many reads does a genotype need at least? 0 uses every genotype.",
        "A genotype with fewer reads than this counts as missing. 0 uses every genotype. The "
        "script uses 30 by default. A higher number is stricter and loses more samples.", 0),
}
UNSURE = re.compile(r"\?+|help|(?:idk|dunno|(?:i am |i'm )?(?:not (?:\w+ )?sure|unsure)|(?:i have )?no (?:idea|clue)|(?:i )?forgot"
                    r"|(?:i )?(?:don'?t|do not|can'?t|cannot) (?:know|remember))"
                    r"(?: (?:it|them|that|this|which one|the (?:number|name|column)|column (?:numbers?|names?)))?(?: by heart)?"
                    r"[ .!?]*", re.I)


def _unsure(value: str) -> bool:
    """Only the whole answer counts, so "not sure, but I think hg19" stays an answer."""
    return bool(UNSURE.fullmatch(" ".join(value.replace("\u2019", "'").split())))


SCOPE_HELP = ("Answer yes if the description above gives the table you want. Answer no if it calculates something else, "
              "or uses other samples or filters.")
LLAMA_ROOT = Path(__file__).resolve().parents[2] / "llama"
MODELS = {
    "cpu": "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
    "gpu": "Qwen3.8-27B-Q6_K.gguf",
}
# Used on a GPU until the larger model has been downloaded.
SMALL_GPU_MODEL = "Meta-Llama-3.1-8B-Instruct-Q5_K_M.gguf"
# Seconds to read the exact text before it goes to Claude.
PAUSE = 10
VCF = (".vcf", ".vcf.gz")
USAGE = 'ai_buddy "QUESTION" [options], see ai_buddy --help'
SHORT_HELP = """\
Turn a question about a VCF into a command that you check and run yourself.

  ai_buddy "extract variants in APP"
  ai_buddy "What percentage of samples have low depth at each site?" --vcf /path/to/my.vcf.gz
  ai_buddy              ask for the question
  ai_buddy scripts      list the scripts that can be used
  ai_buddy check        test that the guided questions still fit your SNPs_buddy folder
  ai_buddy costs        show what Claude has cost you

Common options
  --vcf PATH            your VCF
  --script NAME         use this script
  --set NAME=VALUE      a setting of that script, repeat for more
  --details             also show job limits, conda setup and how to check the result
  --llama cpu|gpu       use a local model on a compute node, for follow-up questions and new scripts
  --writer off          never write a new script. Without it, a new script can cost money
                        if ANTHROPIC_API_KEY is loaded

Keep sample names out of the question. All options: ai_buddy --help-all"""


def _parser(action: str):
    if action != "ask":
        parser = argparse.ArgumentParser(prog=f"ai_buddy {action}", description=ACTIONS[action])
        if action == "scripts":
            parser.add_argument("--search", help="Show only scripts with this text.")
        if action == "costs":
            parser.add_argument("--charged", nargs=2, metavar=("CALL", "USD"),
                                help="Record what the Claude Console shows for a call without a known cost.")
            parser.add_argument("--approve", nargs=2, metavar=("REQUEST", "USD"),
                                help="For a bioinformatician. Allow a request to cost up to this amount, at most 10.")
        else:
            parser.add_argument("--repo", type=Path, default=DEFAULT_REPO, help="SNPs_buddy folder (default the one next to ai_buddy).")
        return parser
    ask = argparse.ArgumentParser(prog="ai_buddy", allow_abbrev=False, add_help=False, usage=USAGE,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("-h", "--help", action="version", version=SHORT_HELP, help="Show the common options.")
    ask.add_argument("--help-all", action="help", help="Show all options.")
    ask.add_argument("--repo", type=Path, default=DEFAULT_REPO, help="SNPs_buddy folder (default the one next to ai_buddy).")
    ask.add_argument("--timings", action="store_true", help="Show how long reading the scripts and each model reply took.")
    ask.add_argument("question", nargs="*", help="Your question, without sample names.")
    ask.add_argument("--task", choices=GUIDED, help="Choose one of the guided questions yourself.")
    ask.add_argument("--vcf", help="Your VCF. Only its header is read.")
    ask.add_argument("--details", action="store_true", help="Also show job limits, conda setup and how to check the result.")
    ask.add_argument("--non-interactive", action="store_true", help="Never ask. Show which options are still needed.")
    ask.add_argument("--script", metavar="NAME", help="Use this script from the SNPs_buddy folder.")
    ask.add_argument("--set", action="append", metavar="NAME=VALUE", help="A setting of that script. Repeat for more.")
    llama = ask.add_argument_group("local model")
    llama.add_argument("--llama", choices=MODELS, help="Use the local model on a CPU or GPU node. Without a question it stays open.")
    llama.add_argument("--session", action="store_true", help="Stay open for follow-up questions, also if a question is given. Stop with /quit.")
    llama.add_argument("--model", type=Path, help="Another GGUF model file.")
    llama.add_argument("--runtime", type=Path, help="Another conda folder with llama-cpp-python.")
    llama.add_argument("--threads", type=int, help="CPU threads (default the cores of the Slurm job, otherwise 4).")
    llama.add_argument("--gpu-layers", type=int, help="Model layers on the GPU, -1 for all (default with --llama gpu).")
    llama.add_argument("--timeout", type=float, default=1200,
                       help="Seconds to wait for one reply of the local model (default 1200, at most 3600).")
    depth = ask.add_argument_group("guided question low-depth")
    depth.add_argument("--threshold", type=int, help="Depths below this number of reads are low.")
    depth.add_argument("--missing", choices=["ignore", "low"], help="Whether a missing depth counts as low.")
    depth.add_argument("--denominator", choices=["all", "observed"], help="Divide by all samples or by those with a depth.")
    depth.add_argument("--empty", choices=["NA", "skip", "zero"], help="With observed, what to show if no sample has a depth.")
    cohort = ask.add_argument_group("guided question cohort-af")
    cohort.add_argument("--cohort", action="append", metavar="NAME=TSV", help="A group and its sample list. Repeat for each group.")
    cohort.add_argument("--sample-column", metavar="COLUMN",
                        help="Number (from 1) or name of the column with sample names.")
    cohort.add_argument("--header", choices=["yes", "no"], help="Whether the first line of the sample lists holds column names.")
    cohort.add_argument("--min-dp", type=int, help="Reads that a genotype needs at least. 0 uses every genotype.")
    job = ask.add_argument_group("Spider job")
    job.add_argument("--cores", type=int, help="CPU cores, each with 8 GB memory (default 2 for low depth, otherwise 4).")
    job.add_argument("--time", metavar="HH:MM:SS", help="Longest run time (default 12 hours for low depth, otherwise 24).")
    job.add_argument("--partition", choices=PARTITIONS, help="Spider partition (default normal).")
    new = ask.add_argument_group("new script")
    new.add_argument("--writer", choices=["auto", "local", "claude", "off"], default="auto",
                     help="Who writes a script when none fits. auto uses the local model on a GPU, "
                          "otherwise Claude if ANTHROPIC_API_KEY is set.")
    new.add_argument("--scripts", type=Path, metavar="DIR",
                     help="Private folder for new scripts (default ~/ai_buddy_scripts).")
    return ask


def _list(catalog: Catalog, search: str = ""):
    print(f"Scripts in {catalog.repo}")
    found = False
    for name, script in catalog.scripts.items():
        settings = ", ".join(item.name for item in script.options)
        task = _task(catalog, name)
        lines = [f"{name} — {script.title}", *([f"Settings — {settings}"] if settings else []),
                 *([f"Guided questions — ai_buddy --task {task}"] if task else [])]
        about = [GUIDED[task].scope, GUIDED[task].plain] if task else []
        if search.casefold() in "\n".join([*lines, script.section, *about]).casefold():
            print("\n  ".join(lines))
            found = True
    if not found:
        print("No script has this text. Try another word, or leave out --search to see all scripts.")


def _names(titles: dict[str, str]):
    for name, title in titles.items():
        print(f"  {name} — {title}")


def _full(text: str, endings: tuple[str, ...] = ()) -> str:
    """The full path of a file. A name in this folder or below ~ is completed if the file is there."""
    if not text or not text.isprintable():
        raise ValueError("Give the path without quotes or special characters.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        if not path.exists():
            raise ValueError(f"{text} is not in this folder, {Path.cwd()}. Give the full path, starting with /. "
                             "In the folder of the file, realpath NAME prints it.")
        path = path.absolute()
    if endings and not path.name.endswith(endings):
        raise ValueError(f"{path.name} does not end in {' or '.join(endings)}.")
    if str(path) != text:
        print(f"Using {path}")
    if not path.exists():
        print(f"Check this: {path} is not on this machine, so nothing in it was checked. Look for a typing mistake.")
    return str(path)


def _group(text: str) -> str:
    name, equals, path = text.partition("=")
    if not equals or not path:
        raise ValueError("Give a name, an equals sign and the path, such as Cases=/path/to/cases.tsv.")
    return f"{name}={_full(path)}"


def _parse(key: str, value: str):
    choice = CHOICES[key]
    if isinstance(choice.answers, int):
        if not value.isascii() or not value.isdigit() or len(value) > 9 or int(value) < choice.answers:
            raise ValueError(f"Enter a whole number of {choice.answers} or more.")
        return int(value)
    if key == "vcf":
        return _full(value, VCF)
    if key == "cohort":
        check_cohorts([value := _group(value)])
        return value
    value = "NA" if value.lower() == "na" else {"y": "yes", "n": "no"}.get(value.lower(), value.lower())
    if value in choice.spoken:
        value = choice.answers[choice.spoken.index(value)]
    if value not in choice.answers:
        raise ValueError(f"Answer {' or '.join(choice.spoken or choice.answers)}.")
    return value


def _first(args):
    """Check the options before the first question, so that no answers are lost on a wrong option."""
    if args.vcf is not None:
        args.vcf = _full(args.vcf, VCF)
    if args.cohort:
        args.cohort = [_group(item) for item in args.cohort]
        check_cohorts(args.cohort)
    for key in ("threshold", "min_dp"):
        if getattr(args, key) is not None and getattr(args, key) < CHOICES[key].answers:
            raise ValueError(f"Use a whole number of {CHOICES[key].answers} or more for --{key.replace('_', '-')}.")
    if args.set and args.script is None:
        raise ValueError("Add --script NAME, so that it is clear which script --set belongs to.")


def _prompt(text: str, parse, help_text: str, default=None):
    """Ask again after an unclear answer. "I don't know" explains the choice instead of ending the command."""
    for _ in range(5):
        value = input(text + " ").strip()
        if not value and default is not None:
            return default
        if _unsure(value):
            print(help_text)
            continue
        try:
            return parse(value)
        except ValueError as exc:
            print(str(exc))
    raise ValueError("Stopped after five answers that did not fit. Nothing was prepared. Start again when you know the answer.")


def _yes(text: str, help_text: str) -> bool:
    def parse(value):
        if value.lower() not in ("yes", "y", "no", "n"):
            raise ValueError("Answer yes or no.")
        return value.lower() in ("yes", "y")
    return _prompt(text + " [yes/no]", parse, help_text)


def _answers(args, keys, count: bool = False) -> bool:
    """Ask what the options left open. With count, show how many questions there are."""
    open_ones = [key for key in keys if getattr(args, key) is None]
    for number, key in enumerate(open_ones, 1):
        choice = CHOICES[key]
        if args.non_interactive:
            values = "NUMBER" if isinstance(choice.answers, int) else "|".join(choice.answers or ()) or "..."
            print(f"{choice.text}\n  --{key.replace('_', '-')} {values}")
            continue
        if key == "denominator" and args.missing == "low":
            # The only total that fits, because a sample that counts as low also has to be in the total.
            print("Samples without a depth count as low, so the percentage divides by all samples.")
            args.denominator = "all"
            continue
        answers = f" [{'/'.join(choice.spoken or choice.answers)}]" if isinstance(choice.answers, tuple) else ""
        step = f"\n{number} of {len(open_ones)}  " if count and len(open_ones) > 1 else ""
        value = _prompt(step + choice.text + answers, lambda text: _parse(key, text), choice.help)
        if key == "cohort":
            value = [value]
            while more := _prompt("Give the next group in the same way, or press Enter if there are no more.",
                                  lambda text: check_cohorts([*value, text := _group(text)]) or text, choice.help, default=""):
                value.append(more)
        setattr(args, key, value)
    return not (open_ones and args.non_interactive)


def _candidate(question: str) -> str | None:
    if re.search(r"\b(cohort[_ -]?af|allele frequenc(?:y|ies)|cohort_af_pvalues)\b", question, re.I):
        return "cohort-af"
    if re.search(r"\b(depth|dp|coverage|low_dp_counts)\b", question, re.I):
        return "low-depth"
    return None


def _clarify(task: str, calculation: str = "") -> int:
    print("Your question does not match this calculation, so no command was prepared.")
    print(GUIDED[task].plain)
    if calculation:
        print(calculation)
    print("Ask the question in other words, or change your answers or options.")
    return 3


def _no_script(args, helper) -> int:
    """Nothing in the folder does this. Say how to get further, the easiest way first."""
    print("Ask a bioinformatician whether a script for this exists elsewhere.")
    if helper is not None and args.writer == "off":
        print("To have a new script written, leave out --writer off.")
    elif _writer(args) is None and (helper is not None or (LLAMA_ROOT / "models").is_dir()):
        print("A model can also write a new script. Use --llama gpu on a GPU node. On a CPU node, --llama cpu with "
              "ANTHROPIC_API_KEY loaded uses Claude, which costs money.")
    return 4


def _covered(args, words: list[str], calculation: str = "") -> bool:
    """Never drop part of a question silently. A batch command stops, a person can agree."""
    if not words:
        return True
    print("The calculation does not use these words of your question: " + ", ".join(words) + ".")
    if args.non_interactive:
        print("Change the options, or leave out the question text to use only the options.")
        return False
    print(calculation or GUIDED[args.task].plain)
    return _yes("If they only describe your data, answer yes. Continue without them?",
                "Answer yes if the calculation above is still what you want. "
                "The listed words then have no effect. Answer no to stop here.")


def _job(args, default: Job) -> Job:
    return default.change(cores=args.cores, time=args.time, partition=args.partition)


def _depth(args, catalog: Catalog, helper=None) -> int:
    if not _answers(args, ("threshold", "missing", "denominator"), count=True):
        return 3
    request = DepthRequest(args.threshold, args.missing, args.denominator)
    if request.denominator == "observed" and args.empty is None:
        if args.non_interactive:
            print(request.example())
        if not _answers(args, ("empty",)):
            return 3
    calculation = request.text(args.empty)
    question = args.question or ""
    if depth_conflict(question, request):
        return _clarify("low-depth", calculation)
    if not _covered(args, unused_depth(question, request, args.empty), calculation):
        return _other_script(args, helper, "low-depth", calculation)
    if args.vcf is None and not args.non_interactive and not request.differences():
        args.vcf = _prompt("\n" + CHOICES["vcf"].text + " Press Enter to fill it in later.", lambda text: _parse("vcf", text),
                           CHOICES["vcf"].help, "") or None
    _vcf(args, "DP")
    message, match = recommend(catalog, request, args.vcf, empty=args.empty, job=_job(args, STREAM),
                               details=args.details)
    print(message)
    if match:
        return 0
    result = _new_script(args, helper, "low-depth", [GUIDED["low-depth"].scope, calculation], search=False)
    return _no_script(args, helper) if result is None else result


CARRY = re.compile(r"\bcarr(?:y|ies|ying|iers?)\b", re.I)


def _carriers(args, helper) -> int:
    """SNPs_buddy has no script for this yet. Say so first, and offer the agreed definition as the start of a new one."""
    print("No script in your SNPs_buddy folder counts carriers per alternate allele yet. Allele frequencies are not the "
          "same, because they count copies and not samples.")
    print(carriers.EXAMPLE)
    result = _new_script(args, helper, settled=[carriers.PURPOSE, carriers.EXAMPLE], search=False)
    return _no_script(args, helper) if result is None else result


def _configure_llama(args):
    if args.threads is None:
        cores = os.environ.get("SLURM_CPUS_PER_TASK", "")
        args.threads = min(int(cores), 128) if cores.isascii() and cores.isdigit() and int(cores) else 4
    chosen = any(getattr(args, key) is not None for key in ("task", *CHOICES))
    # Loading a model takes long, so without a question it stays open for more than one.
    if (args.llama or args.model) and not (args.question or args.non_interactive or args.script or args.set or chosen):
        args.session = True
    if args.llama:
        if args.model is None:
            args.model = LLAMA_ROOT / "models" / MODELS[args.llama]
            small = args.model.with_name(SMALL_GPU_MODEL)
            if args.llama == "gpu" and small.is_file() and not args.model.is_file():
                print(f"{args.model.name} is not in {args.model.parent}. Using the smaller {small.name}, "
                      "which is weaker at writing scripts.", file=sys.stderr)
                args.model = small
        args.runtime = args.runtime or (LLAMA_ROOT / "conda-env" if args.llama == "gpu" else Path(sys.prefix))
    if bool(args.model) != bool(args.runtime):
        raise ValueError("Use --llama cpu or --llama gpu, or give both --model and --runtime.")
    if args.gpu_layers is None:
        args.gpu_layers = -1 if args.llama == "gpu" else 0
    if args.gpu_layers and (args.llama == "cpu" or not args.model):
        raise ValueError("Select --llama gpu for GPU layers or supply a model and CUDA runtime.")
    if args.llama == "gpu" and args.gpu_layers == 0:
        raise ValueError("Choose --llama cpu for zero GPU layers.")
    if args.session:
        if not args.model:
            raise ValueError("Add --llama cpu or --llama gpu to --session.")
        if args.non_interactive or chosen:
            raise ValueError("Leave out --session to use options such as --vcf or --task. In a session you are asked for them.")


def _llama_options(args):
    # A small context keeps CPU memory low. The writing agents need room for a whole script.
    return dict(model=args.model, runtime=args.runtime, threads=args.threads, timeout=args.timeout,
                gpu_layers=args.gpu_layers, context=AGENT_CONTEXT if _writer(args) == "local" else CONTEXT)


def _writer(args) -> str | None:
    """The API key in the environment is the switch for paid requests."""
    if args.model is None or args.writer == "off":
        return None
    if args.writer != "auto":
        return args.writer
    if args.gpu_layers:
        return "local"
    return "claude" if os.environ.get("ANTHROPIC_API_KEY") else None


def _answer(args, words=None):
    """Ask on the terminal. With words, hide private details because the answers go to Claude."""
    def answer(questions):
        if args.non_interactive:
            for item in questions:
                print(f"  Open question: {item['question']} Suggested: {item['suggestion']}")
            raise AgentError("Add these answers to your question and run it again. Nothing was written.")
        print("Press Enter to accept a suggestion.")
        answers = []
        for item in questions:
            reply = input(f"{item['question']}\n  Suggested: {item['suggestion']}\n> ").strip()
            while words is not None and reply:
                shown = _private(reply, words)
                if shown == " ".join(reply.split()):
                    break
                again = input(f"Claude would get: {shown}\nPress Enter to agree, or answer in other words.\n> ").strip()
                if not again:
                    break
                reply = again
            if _unsure(reply):
                reply = item["suggestion"] + " (assumed, because the user did not know)"
            answers.append(f"{item['question']} Answer: {reply or item['suggestion']}")
        return answers if words is None else newscript.clean(answers, words)
    return answer


def _private(value, words):
    removed = []
    value = newscript.clean(value, words, removed)
    if removed:
        print("Left out of the request to Claude: " + ", ".join(removed) + ".")
    return value


def _allowance() -> Decimal:
    try:
        return Decimal(os.environ.get("AI_BUDDY_MONTHLY_USD", "20"))
    except InvalidOperation:
        raise ValueError("Set AI_BUDDY_MONTHLY_USD to a number of dollars.") from None


def _ledger(path: Path) -> Ledger:
    shared = os.environ.get("AI_BUDDY_LAB_LEDGER")
    if shared and not Path(shared).is_absolute():
        raise ValueError("Set AI_BUDDY_LAB_LEDGER to the absolute path of the shared lab ledger.")
    return Ledger(path, shared=Path(shared) if shared else None)


def _claude_team(client, args, settled, work):
    home = Path.home() / ".ai_buddy"
    home.mkdir(mode=0o700, exist_ok=True)
    # Only a digest of the question is stored. Other capitals, punctuation or word order stay the same request,
    # and so does new wording by the local model.
    words = sorted(re.findall(r"\w+", (args.question or "").casefold()))
    digest = hashlib.sha256(json.dumps([words, args.task, list(settled)]).encode()).hexdigest()
    return ClaudeTeam(client, _ledger(home / "ledger.sqlite3"), digest, work.record, _allowance())


def _new_script(args, helper, declined=None, settled=(), search=True, others=None) -> int | str | None:
    """Return an exit code, the name of a guided task that fits after all, or None if nobody can write."""
    writer = _writer(args)
    if writer is None or helper is None:
        return None
    local = LocalTeam(helper, args.model.name)
    with hosted_client(authorized=True) if writer == "claude" else nullcontext() as client:
        try:
            newscript.check_sandbox()
            if writer == "claude" and client is None:
                raise AgentError("Claude is not available. Load ANTHROPIC_API_KEY in this shell, unset "
                                 "ANTHROPIC_CUSTOM_HEADERS, and use the ai_buddy environment.")
            print("No SNPs_buddy script is used for this. The assistant looks at preparing a new one.")
            existing = ({**{name: guided.scope for name, guided in GUIDED.items() if name != declined},
                         **(others or {})} if search else {})
            # The original wording is only ever given to the local model.
            material = {"request": args.question or GUIDED[args.task].scope, "already_settled": list(settled)}
            request = newscript.interview(local, material, _answer(args), existing)
        except AgentError as exc:
            print(str(exc))
            return None
        if isinstance(request, str):
            return request
        work = newscript.Work(args.scripts or newscript.default_folder())
        team, answer = local, _answer(args)
        try:
            if writer == "claude":
                words = _local_words(args)
                request, answer = _private(request, words), _answer(args, words)
                team = _claude_team(client, args, settled, work)
            _show(request)
            if writer == "claude":
                print(f"The text above goes to {team.where}. No path, file or data is sent.")
                if not args.non_interactive:
                    print(f"Press Ctrl-C within {PAUSE} seconds to stop.")
                    sleep(PAUSE)
                request = newscript.interview(team, request, answer)
            else:
                print("The local model does all the work. Nothing leaves this machine.")
            result = newscript.prepare(team, request, answer, work, _local_words(args))
        except BaseException as exc:
            work.write("reason.txt", (str(exc) or "Stopped before the end.") + "\n")
            print(f"No script was prepared. The log is in {work.folder}")
            raise
        finally:
            if cost := team.cost():
                print(f"Claude cost for this request, about ${cost:.2f}.")
    design = result["design"]
    print(f"\nNew script {design['name']}.py in {result['folder']}")
    print(design["summary"])
    print("NOT REVIEWED BY A PERSON. Separate agents checked it, and it gave the expected tables for two "
          "invented examples. Read about.md and ask a bioinformatician before you rely on it.")
    for label, values in (("Rule", design["rules"]), ("Assumption", design["assumptions"]),
                          ("Before you interpret the result", result["limits"])):
        for value in values:
            print(f"  {label} — {value}")
    print("First invented example gives\n" + result["example"].rstrip("\n") + "\n")
    print(newscript.commands(result, _paths(args, design), _job(args, STREAM)))
    return 0


def _local_words(args):
    pairs = [item.partition("=") for item in args.cohort or ()]
    return newscript.private_words([path for path in (args.vcf, *(pair[2] for pair in pairs)) if path],
                                   [pair[0] for pair in pairs])


def _show(request):
    print("This is what I understood.")
    for label in ("goal", "input", "unit", "output"):
        print(f"  {label.capitalize()} — {request[label]}")
    for item in (*request["stated"], *request["answers"]):
        print(f"  Agreed — {item}")


def _paths(args, design) -> dict[str, str]:
    """Only now ask for the real files. No agent sees these paths."""
    paths = {}
    vcfs = [item for item in design["inputs"] if ".vcf" in item["suffix"]]
    for item in design["inputs"]:
        path = args.vcf if args.vcf and vcfs == [item] else None
        if path is None and not args.non_interactive:
            path = _prompt(f"Path of {item['name']} ({item['description']})? Press Enter to fill it in later.", _full,
                           "The file that the new script reads. The Tab key completes a name.", "")
        paths[item["name"]] = path or f"/path/to/{item['name']}{item['suffix']}"
    return paths


def _other_script(args, helper, task, calculation="") -> int:
    """The user or a batch command did not accept a calculation that leaves out part of the question."""
    settled = [f"Settled for an existing script that does not cover the whole question. {calculation}"] if calculation else []
    result = None if args.non_interactive else _new_script(args, helper, task, settled)
    if isinstance(result, str):
        print(f"An existing script may fit after all. Try --task {result}.")
    return _clarify(task, calculation) if not isinstance(result, int) else result


def _lookup(args) -> Catalog:
    start = perf_counter()
    catalog = load_catalog(args.repo)
    if getattr(args, "timings", False):
        print(f"Catalog lookup took {perf_counter() - start:.3f} s.", file=sys.stderr)
    if notice := library.behind(catalog.repo):
        print(notice)
    return catalog


def _task(catalog: Catalog, name: str) -> str | None:
    """The guided questions for a script, as long as it has the settings that they fill in."""
    fits = name in catalog.scripts and library.guided(catalog.scripts[name])
    return next((task for task, script in SCRIPTS.items() if script == name and fits), None)


def _match(args, helper, scripts, question) -> tuple[str | None, list]:
    """The local model may choose from the list. It cannot add a script or an option."""
    start = perf_counter()
    try:
        order = [name for _, name in library.rank(scripts, question)]
        order += [name for name in scripts if name not in order]
        reply = LocalTeam(helper).reply("match", {
            "question": question, "scripts": {name: library.about(scripts[name]) for name in order[:10]}})
    except AgentError:
        print("The local model gave no usable answer, so the scripts are compared by their words.")
        return None, []
    finally:
        if args.timings:
            print(f"Llama match took {perf_counter() - start:.3f} s.", file=sys.stderr)
    return (reply["script"] if reply["script"] in (*scripts, "none") else None), [(item["name"], item["value"]) for item in reply["settings"]]


def _shortlist(args, scripts, helper, question: str, first) -> tuple[list[str], list] | int:
    """At most four scripts, the best first, and the settings that a model pointed to. An exit code if none is chosen."""
    order, proposed = [name for _, name in library.rank(scripts, question)], []
    # Two words of a name or title have to match. One common word such as "variant" is not a match.
    weak = first is None and not library.rank(scripts, question, strong=True)
    if first is None and helper is not None and scripts:
        first, proposed = _match(args, helper, scripts, question)
        if first == "none":
            order = [name for _, name in library.rank(scripts, question, strong=True)]
        weak = weak and first not in scripts
    if first in scripts:
        order = [first, *(name for name in order if name != first)]
    order = order[:4]
    if order and (weak or args.non_interactive and args.script is None):
        print("No script in SNPs_buddy fits your question well. These come closest." if weak else
              "These scripts in SNPs_buddy may fit.")
        for number, name in enumerate(order, 1):
            print(f"  {number} {name} — {scripts[name].title}")
        if args.non_interactive:
            print(f"To use one, add --script {order[0]} and its settings, such as --set name=value.")
            return 3
        choice = _prompt("Type a number to look at that script, or press Enter if none fits.",
                         lambda text: _choice(None, None, text, len(order), least=1) or None,
                         "Each line has the name of a script and what it does. Press Enter if none of them is what you want.", 0)
        order = [order.pop(choice - 1), *order] if choice else []
    return order, proposed


def _library(args, catalog: Catalog, helper, question: str, *, skip=(), first=None, guided=True) -> int | str | None:
    """Return an exit code, the name of a guided task, or None if no script in the folder fits."""
    scripts = {name: script for name, script in catalog.scripts.items() if name not in skip}
    found = _shortlist(args, scripts, helper, question, first)
    if isinstance(found, int) or not found[0]:
        return found if isinstance(found, int) else None
    order, proposed = found
    chosen, values, asked = None, {}, {}
    while True:
        if chosen != order[0]:
            chosen = order[0]
            if args.script is None and guided and (task := _task(catalog, chosen)):
                print(f"\n{chosen} — {scripts[chosen].title}")
                if _yes("Use this script?", "Answer no to see other scripts."):
                    return task
                order.pop(0)
                if not order:
                    return None
                continue
            script = scripts[chosen]
            asked = library.suggest(script, question, proposed)
            values = _given(args, script, asked)
        print(library.describe(script, values, asked, details=args.details))
        if left := library.unused(script, question, values):
            print(f"\nYour question mentions {', '.join(left)}, and no setting or fixed filter has this value.")
        for note in _no_effect(args, script, question, values):
            print("\n" + note)
        if args.non_interactive:
            break
        for number, name in enumerate(order[1:], 2):
            print(("Other scripts\n" if number == 2 else "") + f"  {number} {name} — {scripts[name].title}")
        choice = _prompt("\nPress Enter to use this script. Type name=value to change a setting"
                         + (", a number for another script" if order[1:] else "") + ", or no if none fits.",
                         lambda text: _choice(script, values, text, len(order)),
                         "The first lines say what the script does. If that is not what you want, answer no and a new "
                         "script can be prepared. Settings marked needed are asked next.", "")
        if choice == "":
            break
        if choice is None:
            return None
        if isinstance(choice, int):
            order.insert(0, order.pop(choice - 1))
        else:
            values = choice
    return _command(args, catalog, script, question, values)


def _command(args, catalog: Catalog, script, question: str, values: dict) -> int:
    """Ask what is still needed, check the whole, and show the command."""
    if script.readable:
        needed = script.missing(values)
        if not args.non_interactive:
            needed += [(item.name,) for item in script.options if item.ask and item.name not in values]
        for names in needed:
            if args.non_interactive:
                print("Still needed — " + " or ".join(f"--set {name}=..." for name in names))
                continue
            values = _needed(script, names, values)
        if script.missing(values):
            return 3
    else:
        values = {}
    for path in library.inputs(script, values):
        if not os.path.exists(path):
            print(f"Check this: {path} is not on this machine, so nothing in it was checked. Look for a typing mistake.")
    if not _same_checks(args, script, question, values):
        return 3
    if script.cluster and (args.cores or args.time or args.partition):
        print("The steps of this workflow set their own cores, time and partition, so yours are not used.")
    job = _job(args, next((item.job for item in GUIDED.values() if item.script == script.name), IN_MEMORY))
    print("\n" + library.command(catalog.repo, script, values, job, details=args.details))
    return 0


def _same_checks(args, script, question: str, values: dict) -> bool:
    """A script that the guided questions know gets their checks too when it is chosen by name."""
    if not library.guided(script):
        return True

    def value(name):
        return values.get(name, script.option(name).default)

    if script.name == PILOT:
        request = DepthRequest(int(value("min_dp")), "ignore", "all")
        calculation = request.text()
        words = unused_depth(question, request, None, region=bool(values.get("region")))
        conflict = (depth_conflict(question, request) or args.missing == "low"
                    or args.denominator == "observed" or args.empty is not None
                    or args.threshold is not None and args.threshold != request.threshold)
    else:
        check_cohorts(values.get("cohort", []))
        header = samples.vcf_header(values["vcf"]) if values.get("vcf") else None
        try:
            lists = samples.read(values.get("cohort", []))
            column = samples.column(str(value("sample_column")), lists, header)
            if value("has_header") == "no" and samples.has_header(lists, column, header):
                print("Check this: the first line of your sample lists looks like column names. With has_header=no it is "
                      "read as a sample.")
            for note in samples.check(lists, column, value("has_header") == "yes", header):
                print(note)
        except samples.Unreachable:
            column = int(value("sample_column"))
        except ValueError as exc:
            raise ValueError(str(exc).replace("--header no", "--set has_header=no")) from None
        settings = int(value("min_dp")), column, value("has_header") == "yes"
        calculation = ""
        conflict = cohort_conflict(question, *settings)
        words = unused_cohort(question, *settings, [item.partition("=")[0] for item in values.get("cohort", [])])
    if conflict:
        print(f"Your question asks for something else than {script.name} does with these settings, so no command was "
              "prepared. Change the settings or the question.")
        return False
    return _covered(args, words, calculation or GUIDED[_task_of(script.name)].plain)


def _task_of(name: str) -> str:
    return next(task for task, item in GUIDED.items() if item.script == name)


def _no_effect(args, script, question: str, values: dict) -> list[str]:
    """Options and depths that this script would drop without a word."""
    notes = []
    given = [key for key in CHOICES
             if getattr(args, key) is not None and not (key in ("vcf", "cohort", "min_dp") and script.option(key))]
    if given:
        notes.append(f"This script does not use {', '.join('--' + key.replace('_', '-') for key in given)}, so that has no effect.")
    if option := script.option("min_dp"):
        used = values.get("min_dp", option.default)
        other = {a or b for a, b in _DEPTH.findall(question)} - {used}
        if other:
            notes.append(f"Your question mentions a depth of {' and '.join(sorted(other))}, and min_dp is {used}. Check above what "
                         "min_dp means for this script. Type min_dp=NUMBER to change it.")
    return notes


def _choice(script, values, text: str, count: int, least: int = 2):
    if text.lower() in ("no", "n", "none"):
        return None
    if text.lower() in ("yes", "y") and script:
        return ""
    if text.isascii() and text.isdigit() or script is None:
        if not text.isdigit() or not least <= int(text) <= count:
            raise ValueError(f"Type a number from {least} to {count}." if count > least else f"Type {least}, or no.")
        return int(text)
    return library.assign(script, text, values)


def _given(args, script, values: dict) -> dict:
    """Options of the command line come before words of the question."""
    given = list(args.set or ())
    named = {text.partition("=")[0].strip().lstrip("-").replace("-", "_") for text in given}
    for name, others in (("vcf", [args.vcf] if args.vcf else []), ("cohort", args.cohort or []),
                         ("min_dp", [args.min_dp] if args.min_dp is not None else [])):
        if script.option(name) and name not in named:
            given += [f"{name}={value}" for value in others]
            named |= {name} if others else set()
    values = {name: value for name, value in values.items() if name not in named}
    for text in given:
        values = library.assign(script, text, values, more=True)
    return values


def _checked(script, option, text: str, others: dict) -> str:
    values = library.assign(script, f"{option.name}={text}", {key: value for key, value in others.items() if key != option.name})
    if option.count and len(values[option.name]) != option.count:
        raise ValueError(f"{option.name} takes {option.count} values.")
    return text


def _needed(script, names, values: dict) -> dict:
    options = [script.option(name) for name in names]
    such = " or ".join(f"{item.name}={item.hint}" if len(names) > 1 else item.hint for item in options if item.hint)
    such = f" For example {such}." if such else ""
    if len(names) > 1:
        def parse(text):
            changed = library.assign(script, text, values)
            if not any(name in changed for name in names):
                raise ValueError(f"Give {' or '.join(names)}.")
            return changed
        return _prompt(f"Give one of {', '.join(names)} as name=value.{such}", parse,
                       "\n".join(f"{item.name} — {item.help or 'see the README of SNPs_buddy'}" for item in options))
    option, = options
    default = None
    if option.kind == "output":
        default = Path(option.hint).name if option.hint else script.path.stem + ".tsv"
        such = f" Press Enter for {default}."
    explain = option.help or script.section.strip()[:1500] or "The script does not explain this setting."
    if option.count:
        such = f" Give {option.count} values with spaces between them." + such
    elif option.ask:
        such = " The script does not say if this is needed. Press Enter to leave it out."
    text = _prompt(f"{option.name}?" + (f" {option.help}" if option.help else "") + such,
                   lambda text: _checked(script, option, text, values), explain, "" if option.ask else default)
    if option.ask and not text:
        return values
    values = library.assign(script, f"{option.name}={text}", values)
    while option.many == "append" and (more := _prompt(f"Another {option.name}? Press Enter to finish.",
                                                       lambda text: _checked(script, option, text, values), explain, "")):
        values = library.assign(script, f"{option.name}={more}", values, more=True)
    return values


_VAGUE = set("a an and biological data genetic genetics genomic goal input inputs of or output question requested "
             "result results the type unit analysis unknown unresolved".split())


def _suggestion(args, helper, question, previous) -> str | None:
    """Only for wording that matches no script. The reply can point to a guided question but never confirms it."""
    start = perf_counter()
    try:
        reply = LocalTeam(helper).reply("clarify", {
            "question": question, **({"previous_topic": GUIDED[previous].scope} if previous else {})})
    except AgentError:
        # Suggestions are optional, so a bad reply costs neither the answer nor the loaded model.
        print("The local model gave no usable answer. Continuing with the built-in questions.")
        return None
    finally:
        if args.timings:
            print(f"Llama reply took {perf_counter() - start:.3f} s.", file=sys.stderr)
    lines = [("Goal", reply["goal"]), ("Input", ", ".join(reply["inputs"])), ("Unit", reply["unit"]),
             ("Output", reply["output"]), *(("Open question", item) for item in reply["questions"])]
    # A small model can copy the words of its instructions, which tells the user nothing.
    lines = [(label, text) for label, text in lines if set(re.findall(r"[^\W_]+", text.casefold())) - _VAGUE]
    if lines:
        print("This is how the local model reads your question. Check it, because it can be wrong.")
        for label, text in lines:
            print(f"  {label} — {text}")
    return _candidate(reply["goal"])


def _vcf(args, field: str = ""):
    """Only the header of the VCF is read, by this program and never by a model."""
    header = samples.vcf_header(args.vcf) if args.vcf else None
    if header is None and args.vcf and os.path.exists(args.vcf):
        print(f"Check this: {args.vcf} cannot be read as a VCF, so nothing in it was checked.")
    elif header and field and field not in header.formats:
        print(f"Check this: the header of your VCF has no FORMAT/{field}, which this calculation needs.")
    return header


def _sample_ids(args) -> bool:
    """Read what the files can answer. The printed IDs stay on this screen."""
    header = _vcf(args)
    try:
        ready = _look_up(args, samples.read(args.cohort), header)
    except samples.Unreachable as exc:
        print(exc)
        if args.sample_column is not None:
            args.sample_column = _parse("sample_column", args.sample_column)
        ready = _answers(args, ("sample_column", "header"))
    return _depth_filter(args, header) and ready


def _look_up(args, manifests, header) -> bool:
    if args.sample_column is not None:
        args.sample_column = samples.column(args.sample_column, manifests, header)
    else:
        print(samples.overview(manifests, header, examples=not args.non_interactive))
        best, note = samples.suggest(manifests, header)
        if note:
            print(note)
        if args.non_interactive:
            print("Which column has the sample names? " + (f"Suggested: --sample-column {best}" if best else
                                                         "Use --sample-column with its number or name."))
            return False
        text = "Which column has the sample names? Give its number or name."
        args.sample_column = _prompt(text + (f" Press Enter for {best}." if best else ""),
                                     lambda value: samples.column(value, manifests, header),
                                     "Look for the names that are also in the VCF. The tables above show the first "
                                     "rows of each file" + (f". Column {best} fits best." if best else "."), best)
    if args.header is None:
        known = samples.has_header(manifests, args.sample_column, header)
        if known is None:
            if not _answers(args, ("header",)):
                return False
        else:
            args.header = "yes" if known else "no"
            print("The first row is not a sample in the VCF, so it is skipped as a header." if known and header else
                  "The first row holds column names, so it is skipped." if known else
                  "The first row already holds a sample, so it is used.")
    for note in samples.check(manifests, args.sample_column, args.header == "yes", header):
        print(note)
    return True


def _depth_filter(args, header) -> bool:
    without = header is not None and "DP" not in header.formats
    if without and args.min_dp != 0:
        print("Check this: the header of your VCF has no FORMAT/DP, so the script probably stops with a depth filter. "
              "Use 0 for no filter.")
    if args.min_dp is None and not args.non_interactive:
        wanted = {int(a or b) for a, b in _DEPTH.findall(args.question or "")}
        default = 0 if without else wanted.pop() if len(wanted) == 1 else None
        text = CHOICES["min_dp"].text
        if default is not None:
            text += f" Press Enter for {default}" + ("." if without else " from your question.")
        args.min_dp = _prompt(text, lambda value: _parse("min_dp", value), CHOICES["min_dp"].help, default)
    return _answers(args, ("min_dp",))


# A number counts as a depth only next to a depth word, so "at least 95% call rate" does not.
_DEPTH = re.compile(r"\b(?:depth|dp|coverage)(?: of)?(?: at least|\s*(?:>=|≥|=))?\s*(\d{1,4})\b(?![.,]\d|\s*%)"
                    r"|(?:at least|minimum(?: of)?|>=|≥)\s*(\d{1,4})\s*(?:x|reads|depth|dp)\b", re.I)


def _better(scripts, question: str, name: str) -> bool:
    """Another script fits the words clearly better than the one that a keyword points to."""
    ranked = library.rank(scripts, question)
    if not ranked or ranked[0][1] in SCRIPTS.values():
        return False
    if name not in scripts:
        return bool(library.rank(scripts, question, strong=True))
    score = {script: value for value, script in ranked}
    return ranked[0][0] > 1.3 * score.get(name, 0)


def _changed(args, name: str):
    """The guided choices do not fit this script. Never drop one silently."""
    print(f"{name} in your folder has other settings than the guided questions, so they are read from the code.")
    given = [key for key in CHOICES if key not in ("vcf", "cohort") and getattr(args, key) is not None]
    if given:
        raise ValueError(f"Leave out {', '.join('--' + key.replace('_', '-') for key in given)}. "
                         f"Give settings with --script {name} --set name=value.")


def _find(args, catalog, helper, question, previous) -> int | str:
    """Return an exit code or a guided task. New work starts only when no script in the folder fits."""
    scripts = catalog.scripts
    task, declined = _candidate(question), ()
    if task and _better(scripts, question, SCRIPTS[task]):
        task = None
    if task is None and CARRY.search(question) and not _better(scripts, question, ""):
        return _carriers(args, helper)
    searched = task is None
    if searched:
        result = _library(args, catalog, helper, question)
        if result is not None:
            return result
        if helper is not None and _writer(args) is None:
            task = _suggestion(args, helper, question, previous)
    name = SCRIPTS.get(task)
    changed = name in scripts and _task(catalog, name) is None
    if changed or name in scripts and library.beyond(scripts[name], question):
        if changed:
            _changed(args, name)
        # The guided questions do not fit, so read the settings from the script.
        result = _library(args, catalog, None, question, first=name, guided=False)
        if result is not None:
            return result
        declined = (SCRIPTS[task],)
    elif task:
        print(GUIDED[task].plain)
        if args.non_interactive:
            print(f"If this is what you need, add --task {task} and the options below. "
                  "If not, leave out --non-interactive and answer no.")
            _answers(args, [key for key in GUIDED[task].choices if key != "empty"])
            return 3
        if _yes("Is that what you need?", SCOPE_HELP):
            return task
        declined = (SCRIPTS[task],)
        # The first search already offered every script, so the model does not repeat it.
        result = None if searched else _library(args, catalog, helper, question, skip=declined)
        if result is not None:
            return result
    others = {name: script.title for name, script in scripts.items() if name not in (*declined, *SCRIPTS.values())}
    result = _new_script(args, helper, task if declined else None, others=others)
    if result in others:
        result = _library(args, catalog, None, question, first=result)
    if result is not None:
        return result
    print("No script was chosen. These are the scripts in your SNPs_buddy folder.")
    _names({name: script.title for name, script in scripts.items()})
    _no_script(args, helper)
    return 3


def ask(args, catalog: Catalog, *, helper=None, previous=None) -> int:
    question = args.question or (GUIDED[args.task].scope if args.task else "")
    if not question:
        if args.non_interactive:
            print("Give a question, or choose one with --task.")
            return 3
        question = input("What would you like to calculate? ").strip()
        args.question = question
    if not question.strip():
        raise ValueError("Please enter a question.")
    if len(question) > 4000:
        raise QuestionError("Use at most 4,000 characters for the question.")
    if args.script is not None:
        if args.task or args.script not in catalog.scripts:
            raise ValueError("Use --script without --task, and with one of these names.\n" + "\n".join(catalog.scripts))
        result = _library(args, catalog, None, question, first=args.script)
        return 3 if result is None else result
    candidate = _candidate(question)
    if args.question and args.task and candidate and candidate != args.task:
        return _clarify(args.task)
    if args.task is None:
        result = _find(args, catalog, helper, question, previous)
        if isinstance(result, int):
            return result
        args.task = result
    elif _task(catalog, SCRIPTS[args.task]) is None and SCRIPTS[args.task] in catalog.scripts:
        _changed(args, SCRIPTS[args.task])
        result = _library(args, catalog, None, question, first=SCRIPTS[args.task], guided=False)
        return 3 if result is None else result
    guided = GUIDED[args.task]
    if guided.script not in catalog.scripts:
        raise ValueError(f"{guided.script} is not in {catalog.repo}. Get the current SNPs_buddy there first.")
    if other := [key for key in CHOICES if key not in guided.choices and getattr(args, key) is not None]:
        raise ValueError(f"{guided.script} does not use {', '.join('--' + key.replace('_', '-') for key in other)}. "
                         "Leave that out.")
    return (_depth if args.task == "low-depth" else _cohort)(args, catalog, helper)


def _cohort(args, catalog: Catalog, helper=None) -> int:
    if args.non_interactive and (args.vcf is None or args.cohort is None):
        _answers(args, GUIDED["cohort-af"].choices)
        return 3
    _answers(args, ("vcf", "cohort"))
    if not _sample_ids(args):
        return 3
    header, question = args.header == "yes", args.question or ""
    labels = [item.partition("=")[0] for item in args.cohort]
    depth = f"with at least {args.min_dp} reads (FORMAT/DP >= {args.min_dp})" if args.min_dp else "without a depth filter"
    calculation = (f"It uses complete genotypes {depth}. The FILTER column is not checked. "
                   f"The sample names are in column {args.sample_column}, and the first line of each list "
                   f"{'holds column names' if header else 'is a sample'}. The frequency divides copies of the allele by all "
                   "called alleles. The percentage of missing samples is of the samples found in the VCF.")
    settings = args.min_dp, args.sample_column, header
    if cohort_conflict(question, *settings):
        return _clarify("cohort-af", calculation)
    if not _covered(args, unused_cohort(question, *settings, labels), calculation):
        return _other_script(args, helper, "cohort-af", calculation)
    print(recommend_cohort(catalog, args.vcf, args.cohort, sample_column=args.sample_column,
                           has_header=header, min_dp=args.min_dp, job=_job(args, IN_MEMORY),
                           details=args.details))
    return 0


def _session(args) -> int:
    previous = None
    question = args.question
    print("Ask one question after another. A local model helps when the built-in questions do not fit. It loads when it is "
          "first needed, which can take minutes.")
    print("Keep paths and sample names out of your questions. You confirm the choices for each question again.")
    with llama_session(**_llama_options(args)) as helper:
        while True:
            try:
                question = (question if question is not None else input("Question (/new, /quit)> ")).strip()
                if question == "/quit":
                    return 0
                if question == "/new":
                    previous = None
                    print("Topic cleared. The next question starts fresh.")
                elif question:
                    # A fresh questionnaire prevents reusing file paths or biological parameters.
                    turn = argparse.Namespace(**vars(args))
                    turn.question = question
                    catalog = _lookup(args)
                    ask(turn, catalog, helper=helper, previous=previous)
                    if turn.task:
                        previous = turn.task
            except EOFError:
                return 0
            except (QuestionError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
            question = None


ACTIONS = {"scripts": "List the scripts in the SNPs_buddy folder.",
           "check": "Run the tests of ai_buddy on the SNPs_buddy folder next to it, for example after git pull there.",
           "costs": "Show what your Claude requests cost. Nothing is sent."}


def _check() -> int:
    """The warnings and settings of the guided questions are written for the scripts as they were. The tests notice a change."""
    folder = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=folder,
                          capture_output=True, text=True)
    counted = re.search(r"Ran (\d+) tests?", done.stderr)
    if done.returncode == 0 and counted and "skipped" not in done.stderr:
        print(f"All {counted[1]} tests pass. The guided questions fit the scripts in {DEFAULT_REPO}.")
        return 0
    print("\n".join(line for line in done.stderr.splitlines() if line.startswith(("FAIL", "ERROR", "Ran", "OK", "FAILED"))))
    print(f"ai_buddy does not fit the scripts in {DEFAULT_REPO} at this moment, or its environment is not complete. "
          "Show this to a bioinformatician. Until then, check every command with the README of SNPs_buddy.")
    return 1


def _costs(args) -> int:
    path = Path.home() / ".ai_buddy" / "ledger.sqlite3"
    if not path.is_file():
        print("No request was sent to Claude from this account, so nothing was charged.")
        return 0
    ledger = _ledger(path)
    if args.charged:
        ledger.reconcile(int(args.charged[0]) if args.charged[0].isdigit() else 0, Decimal(args.charged[1]))
    if args.approve:
        ledger.record_approval(args.approve[0], Decimal(args.approve[1]))
    print(ledger.overview())
    return 0


def _keys():
    """Arrow keys at a prompt, and the Tab key to complete a file name."""
    try:
        import readline
    except ImportError:
        return
    def complete(text, state):
        found = sorted(glob(os.path.expanduser(text) + "*"))
        return (found[state] + "/" * os.path.isdir(found[state])) if state < len(found) else None
    readline.set_completer_delims(" \t\n=")
    readline.set_completer(complete)
    readline.parse_and_bind("tab: complete")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    action = argv.pop(0) if argv and argv[0] in ("ask", *ACTIONS) else "ask"
    parser = _parser(action)
    args = parser.parse_intermixed_args(argv) if action == "ask" else parser.parse_args(argv)
    try:
        if action == "check":
            return _check()
        if action == "costs":
            return _costs(args)
        if action == "ask":
            args.question = " ".join(args.question) or None
            # When a Slurm session runs out of time, still record a call that was under way.
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
            if sys.stdin.isatty():
                _keys()
            _configure_llama(args)
            _job(args, STREAM)  # Reject an impossible allocation before any question.
            _first(args)
            if args.session:
                return _session(args)
        catalog = _lookup(args)
        if action == "scripts":
            _list(catalog, args.search or "")
            return 0
        with llama_session(**_llama_options(args)) if args.model else nullcontext() as helper:
            return ask(args, catalog, helper=helper)
    except CatalogError as exc:
        print(f"Cannot read the SNPs_buddy scripts. {exc}", file=sys.stderr)
    except (LlamaError, ValueError, InvalidOperation) as exc:
        print(str(exc) or "Give the amount as a number, such as 0.26.", file=sys.stderr)
    except sqlite3.Error:
        print("Cannot verify Claude costs. Check ~/.ai_buddy and AI_BUDDY_LAB_LEDGER before trying again.", file=sys.stderr)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # The reader, such as head, has seen enough.
        return 0
    except OSError:
        print("Cannot open a file. Check that you can read the SNPs_buddy folder and write in your folder for new scripts.", file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Nothing was started.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
