"""Ask for choices that affect the result. Only users run the displayed steps."""

import argparse
import json
from pathlib import Path
import re
import sys
from time import perf_counter

from .budget import Gap
from . import carriers
from .carriers import CarrierRequest
from .catalog import CARRIER, CATALOG, COHORT, Catalog, CatalogError, DEFAULT_REPO, PILOT, ScriptChanged, load_catalog
from .llama import LlamaError, QuestionError, ReplyError, clarification_session, clarify
from .pilot import DepthRequest, recommend, recommend_cohort
from .queue import enqueue
from .scope import (carrier_conflict, cohort_conflict, depth_conflict, unused_carriers, unused_cohort,
                    unused_depth)


SCOPES = {
    "carriers": carriers.PURPOSE,
    "low-depth": ("Whole multi-sample VCF, one row per record, count and percentage with FORMAT/DP "
                  "strictly below a threshold, no other filters or sample subsets"),
    "cohort-af": ("Filtered VCF and cohort manifests, one TSV row per single-character REF/ALT pair "
                  "with cohort allele frequencies, missingness, pairwise odds ratios and Fisher p-values"),
}
SCRIPTS = {"carriers": CARRIER, "low-depth": PILOT, "cohort-af": COHORT}
DEPTH_CHOICES = {
    "threshold": "Below how many reads is DP low? Use a strict integer cutoff.",
    "missing": "For the count, ignore missing DP or count it as low? [ignore/low]",
    "denominator": "Divide by all samples or only those with reported DP? [all/observed]",
}
CARRIER_CHOICES = {
    "ploidy": "Confirm diploid genotypes for all called samples. [diploid]",
    "missing_gt": "Exclude missing and partially missing genotypes? [exclude]",
}
COHORT_CHOICES = {
    "vcf": "Absolute VCF path?",
    "cohort": "Cohort label and absolute manifest path? [NAME=/path/to/table.tsv]",
    "sample_column": "Which column contains sample IDs? Count from 1.",
    "header": "Do all the manifests have a header? [yes/no]",
    "min_dp": "Minimum DP in reads? Use 0 to disable filtering.",
}


QUESTIONS = {"low-depth": DEPTH_CHOICES, "carriers": CARRIER_CHOICES, "cohort-af": COHORT_CHOICES}
LLAMA_ROOT = Path(__file__).resolve().parents[2] / "llama"
MODELS = {
    "cpu": "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
    "gpu": "Meta-Llama-3.1-8B-Instruct-Q5_K_M.gguf",
}


def _parser():
    parser = argparse.ArgumentParser(prog="python -m ai_buddy", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("catalog", help="Verify and list the local reviewed snapshot.")
    listing.add_argument("--search", help="Filter catalog text by a literal phrase.")
    ask = sub.add_parser("ask", help="Clarify a question and display a recommendation.", allow_abbrev=False)
    for command in (listing, ask):
        command.add_argument("--repo", type=Path, default=DEFAULT_REPO, help="Local SNPs_buddy checkout.")
        command.add_argument("--catalog", type=Path, default=CATALOG, metavar="FILE",
                             help="Trusted reviewed catalog, including a staged post-merge pin.")
        command.add_argument("--timings", action="store_true",
                             help="Show catalog and optional Llama time on stderr. The first reply includes model loading.")
    ask.add_argument("question", nargs="?", help="Short question without private paths or identifiers.")
    ask.add_argument("--task", choices=SCOPES, help="Confirm the scope and output. " + ". ".join(SCOPES.values()))
    ask.add_argument("--vcf", help="Absolute input path for display only.")
    ask.add_argument("--non-interactive", action="store_true", help="Show unanswered choices without prompting.")
    llama = ask.add_argument_group("local Llama")
    llama.add_argument("--llama", choices=MODELS, help="Use the local 3B CPU or 8B GPU preset.")
    llama.add_argument("--session", action="store_true", help="Keep Llama loaded for follow-ups. Use /new or /quit.")
    llama.add_argument("--model", type=Path, help="Override the local GGUF model file.")
    llama.add_argument("--runtime", type=Path, help="Override the llama-cpp-python conda prefix.")
    llama.add_argument("--threads", type=int, default=4, help="CPU threads for prompts and replies (default 4).")
    llama.add_argument("--gpu-layers", type=int, help="GPU layers, -1 for all (GPU default), 0 for CPU.")
    llama.add_argument("--timeout", type=float, default=120, help="Seconds per reply, including initial load (default 120).")
    depth = ask.add_argument_group("low-depth")
    depth.add_argument("--threshold", type=int, help="Strict upper bound on low depth in reads.")
    depth.add_argument("--missing", choices=["ignore", "low"], help="Missing DP in the numerator.")
    depth.add_argument("--denominator", choices=["all", "observed"], help="All samples or only reported DP.")
    depth.add_argument("--empty", choices=["NA", "skip", "zero"], help="Policy for zero reported depths.")
    carrier = ask.add_argument_group("carriers")
    carrier.add_argument("--ploidy", choices=["diploid"], help="Require diploid GT calls.")
    carrier.add_argument("--missing-gt", choices=["exclude"], help="Exclude partial and missing GT.")
    cohort = ask.add_argument_group("cohort-af")
    cohort.add_argument("--cohort", action="append", metavar="NAME=TSV", help="One manifest per flag.")
    cohort.add_argument("--sample-column", type=int, help="1-based sample ID column in all manifests.")
    cohort.add_argument("--header", choices=["yes", "no"], help="Header present in all manifests?")
    cohort.add_argument("--min-dp", type=int, help="Minimum DP. Use 0 to disable.")
    change = ask.add_argument_group("local change request")
    change.add_argument("--request-change", action="store_true", help="Prepare a confirmed gap locally. No API call.")
    change.add_argument("--queue", type=Path, metavar="DIR", help="Save the request to a private 0700 directory.")
    return parser


def _list(catalog: Catalog, search: str = ""):
    print(f"Reviewed local main at {catalog.revision}")
    found = False
    fields = ("support", "interface", "environment", "assumptions", "output", "side_effects", "example", "synthetic")
    for name, entry in catalog.scripts.items():
        note = ["Changed on main since this review. Check it before use."] if name in catalog.changed else []
        text = "\n  ".join([name, *note, *(entry[field] for field in fields if field in entry)])
        if search.casefold() in text.casefold():
            print(text)
            found = True
    if not found:
        print("No literal text match. Check synonyms or review the full catalog.")


def _answers(args, choices: dict[str, str]) -> bool:
    pending = False
    for key, prompt in choices.items():
        if getattr(args, key) is not None:
            continue
        if args.non_interactive:
            print(f"{prompt} (--{key.replace('_', '-')})")
            pending = True
            continue
        value = input(prompt + " ").strip()
        if key in ("threshold", "sample_column", "min_dp"):
            if not value.isascii() or not value.isdigit() or len(value) > 9:
                raise ValueError(f"{prompt} Enter an integer.")
            value = int(value)
        elif key == "cohort":
            manifests = [value]
            while more := input("Another NAME=TSV? Press Enter to finish. ").strip():
                manifests.append(more)
            value = manifests
        elif key != "vcf":
            value = value.lower()
            if key == "empty" and value == "na":
                value = "NA"
        setattr(args, key, value)
    return not pending


def _candidate(question: str) -> str | None:
    if re.search(r"\b(carriers?|carrier_counts)\b", question, re.I):
        return "carriers"
    if re.search(r"\b(cohort[_ -]?af|allele frequenc(?:y|ies)|cohort_af_pvalues)\b", question, re.I):
        return "cohort-af"
    if re.search(r"\b(depth|dp|coverage|low_dp_counts)\b", question, re.I):
        return "low-depth"
    return None


def _clarify(task: str, calculation: str = "") -> int:
    print("Please clarify the question before continuing.")
    print(SCOPES[task] + ".")
    if calculation:
        print(calculation)
    print("No command or change request was prepared.")
    return 3


def _covered(args, words: list[str], calculation: str = "") -> bool:
    """Never drop part of a question silently. A batch command stops, a person can agree."""
    if not words:
        return True
    print("These parts of your question are not covered by your choices: " + ", ".join(words) + ".")
    if args.non_interactive:
        print("Change the options, or leave out the question text to use only the options.")
        return False
    print(calculation or SCOPES[args.task] + ".")
    return input("Continue without them? [yes/no] ").strip().lower() in ("yes", "y")


def _depth(args, catalog: Catalog) -> int:
    if not _answers(args, DEPTH_CHOICES):
        return 3
    request = DepthRequest(args.threshold, args.missing, args.denominator)
    if request.denominator == "observed" and args.empty is None:
        if args.non_interactive:
            print(request.example())
        prompt = "If no depths are reported, mark the percentage NA, skip the row or report zero? [NA/skip/zero]"
        if not _answers(args, {"empty": prompt}):
            return 3
    all_missing = args.empty or ("0.00%" if request.missing == "ignore" else "100.00%")
    calculation = (f"Selected FORMAT/DP < {request.threshold} reads. Missing DP in count = {request.missing}. "
                   f"Denominator = {request.denominator}. All depths missing = {all_missing}.")
    question = args.question or ""
    if (depth_conflict(question, request)
            or not _covered(args, unused_depth(question, request, args.empty), calculation)):
        return _clarify("low-depth", calculation)
    message, match = recommend(catalog, request, args.vcf, empty=args.empty)
    print(message)
    if match:
        return 0
    if args.request_change:
        if request != DepthRequest(10, "ignore", "observed") or args.empty != "NA":
            print("This policy needs a separate manual check. No change request was prepared.")
            return 4
        _queue(args, catalog, request, args.empty)
    return 4


def _queue(args, catalog: Catalog, request, empty=None):
    if catalog.moved:
        print("SNPs_buddy main differs from the reviewed revision. Align them before requesting a change. "
              "No change request was prepared.")
        return
    gap = Gap.confirm(catalog, request, empty=empty)
    if args.queue is not None:
        enqueue(args.queue, gap)
        print(f"Queued locally under {gap.key}. Saved on this machine. Dispatcher intake is unconfirmed. "
              "No API call made.")
    else:
        print(f"Local specification {gap.key}. Use --queue DIR to save it. No API call made.")
    print(json.dumps(gap.spec(), sort_keys=True))


def _carriers(args, catalog: Catalog) -> int:
    if args.vcf is not None and (not args.vcf.isprintable() or not args.vcf.startswith("/")
                                 or not args.vcf.endswith(".vcf")):
        raise ValueError("The carrier command requires an absolute plain .vcf path.")
    if carrier_conflict(args.question or ""):
        return _clarify("carriers")
    print(carriers.PURPOSE + ".")
    print(carriers.EXAMPLE)
    if not _answers(args, CARRIER_CHOICES):
        return 3
    if not _covered(args, unused_carriers(args.question or "")):
        return _clarify("carriers")
    request = CarrierRequest(args.ploidy, args.missing_gt)
    differences = request.differences(catalog)
    if not differences:
        print(f"Reviewed main — {carriers.CARRIER} at {catalog.revision}")
        print(carriers.commands(catalog.repo / ".git", catalog.revision, args.vcf))
        return 0
    print(f"Checked reviewed main at {catalog.revision}. {differences[0]}")
    print("Cohort allele frequencies are a different measure. No paid call made.")
    if args.request_change:
        _queue(args, catalog, request)
    return 4


def _configure_llama(args):
    if args.llama:
        args.model = args.model or LLAMA_ROOT / "models" / MODELS[args.llama]
        args.runtime = args.runtime or (LLAMA_ROOT / "conda-env" if args.llama == "gpu" else Path(sys.prefix))
    if bool(args.model) != bool(args.runtime):
        raise ValueError("Supply both --model and --runtime for local Llama or select --llama cpu or gpu.")
    if args.gpu_layers is None:
        args.gpu_layers = -1 if args.llama == "gpu" else 0
    if args.gpu_layers and (args.llama == "cpu" or not args.model):
        raise ValueError("Select --llama gpu for GPU layers or supply a model and CUDA runtime.")
    if args.llama == "gpu" and args.gpu_layers == 0:
        raise ValueError("Choose --llama cpu for zero GPU layers.")
    if args.session:
        if not args.model:
            raise ValueError("Choose --llama cpu or --llama gpu for a local session.")
        if (args.non_interactive or args.request_change or args.queue is not None
                or any(getattr(args, key) is not None for key in
                       ("task", "empty", *DEPTH_CHOICES, *CARRIER_CHOICES, *COHORT_CHOICES))):
            raise ValueError("Use --session with an optional question. Supply analysis choices at the prompts. "
                             "Use a separate one-shot command for a change request.")


def _llama_options(args):
    return dict(model=args.model, runtime=args.runtime, threads=args.threads, timeout=args.timeout,
                gpu_layers=args.gpu_layers)


def _lookup(args) -> Catalog:
    start = perf_counter()
    catalog = load_catalog(args.repo, args.catalog, allow_moved=True)
    if args.timings:
        print(f"Catalog lookup took {perf_counter() - start:.3f} s.", file=sys.stderr)
    if catalog.moved:
        print("SNPs_buddy main differs from the reviewed revision. Pull it, or review newer commits. Unchanged scripts stay available.")
        if catalog.added:
            print("Not reviewed yet — " + ", ".join(catalog.added))
    return catalog


def ask(args, catalog: Catalog, *, session_ask=None, previous=None) -> int:
    if args.queue is not None and not args.request_change:
        raise ValueError("--queue requires an explicit --request-change.")
    question = args.question or SCOPES.get(args.task)
    if not question:
        if args.non_interactive:
            print("Supply a question or confirm the scope with --task.")
            return 3
        question = input("What would you like to calculate? ").strip()
        args.question = question
    if not question.strip():
        raise ValueError("Please enter a question.")
    candidate = _candidate(question)
    if args.question and ((args.task and candidate and candidate != args.task)
                          or (args.request_change and candidate is None)):
        if args.task:
            return _clarify(args.task)
        print("Please clarify the scope before requesting a change.")
        return 3
    if args.model:
        start = perf_counter()
        reply = None
        try:
            if session_ask is None:
                reply = clarify(question, **_llama_options(args))
            else:
                hint = SCOPES.get(previous) if candidate is None or candidate == previous else None
                reply = session_ask(question, previous=hint)
        except ReplyError:
            # Suggestions are optional, so one bad reply costs neither the answer nor the loaded model.
            print("Local Llama gave an unusable reply. Continuing with the questionnaire.")
        if args.timings:
            print(f"Llama reply took {perf_counter() - start:.3f} s.", file=sys.stderr)
        if reply is not None:
            print("Local Llama suggestions for review only. Check them against your question.")
            for label, field in (("Goal", reply.goal), ("Input", ", ".join(reply.inputs)),
                                 ("Unit", reply.unit), ("Output", reply.output)):
                print(f"  {label} — {field}")
            for item in reply.questions:
                print(f"  Unresolved — {item}")
            # A suggestion can prompt a scope question but cannot confirm the task.
            candidate = candidate or _candidate(reply.goal)
    else:
        print("Local questionnaire. No model used.")
    task = args.task or candidate
    if task is None:
        print("Check these candidates manually. An unknown task is not a confirmed gap.")
        _list(catalog)
        return 3
    if args.task is None:
        print(SCOPES[task] + ".")
        if args.non_interactive:
            print(f"If this matches, use --task {task} to confirm the scope and output.")
            _answers(args, QUESTIONS[task])
            return 3
        if input("Does this describe your question and desired output? [yes/no] ").strip().lower() not in ("yes", "y"):
            print("Scope unresolved. Check candidates before requesting code.")
            _list(catalog)
            return 3
        args.task = task
    if SCRIPTS[task] in (*catalog.changed, *catalog.added):
        raise ScriptChanged(f"{SCRIPTS[task]} or its environment differs on main from the reviewed version. "
                            "Check it and update the catalog first.")
    if task == "carriers":
        if args.empty is not None or any(getattr(args, key) is not None
                                         for key in (*DEPTH_CHOICES, *COHORT_CHOICES) if key != "vcf"):
            raise ValueError("The carrier summary does not accept depth or cohort settings.")
        return _carriers(args, catalog)
    if any(getattr(args, key) is not None for key in CARRIER_CHOICES):
        raise ValueError("Use genotype settings only for carriers.")
    if task == "low-depth":
        if any(getattr(args, key) is not None for key in COHORT_CHOICES if key != "vcf"):
            raise ValueError("The whole-file depth summary does not accept cohort settings.")
        return _depth(args, catalog)
    if args.empty is not None or any(getattr(args, key) is not None for key in DEPTH_CHOICES):
        raise ValueError("The cohort summary does not accept low-depth counting options.")
    if not _answers(args, COHORT_CHOICES):
        return 3
    if args.header not in ("yes", "no"):
        raise ValueError("Choose yes or no for the manifest header.")
    header, question = args.header == "yes", args.question or ""
    labels = [item.partition("=")[0] for item in args.cohort]
    calculation = (f"Complete GT calls, {f'FORMAT/DP >= {args.min_dp} reads' if args.min_dp else 'no depth filter'}, "
                   f"no FILTER check. Sample column {args.sample_column}, header = {args.header}. "
                   "AF divides ALT copies by called alleles. Missingness uses matched samples.")
    settings = args.min_dp, args.sample_column, header
    if (cohort_conflict(question, *settings)
            or not _covered(args, unused_cohort(question, *settings, labels), calculation)):
        return _clarify("cohort-af", calculation)
    print(recommend_cohort(catalog, args.vcf, args.cohort, sample_column=args.sample_column,
                           has_header=header, min_dp=args.min_dp))
    return 0


def _session(args) -> int:
    previous = None
    question = args.question
    print("Local Llama session. The first question loads the model. Keep paths and identifiers out of questions.")
    print("Only the last confirmed topic is used as a hint. Confirm all analysis choices each time.")
    with clarification_session(**_llama_options(args)) as session_ask:
        while True:
            try:
                question = (question if question is not None else input("Question (/new, /quit)> ")).strip()
                if question == "/quit":
                    return 0
                if question == "/new":
                    previous = None
                    print("Topic cleared.")
                elif question:
                    # A fresh questionnaire prevents reusing file paths or biological parameters.
                    turn = argparse.Namespace(**vars(args))
                    turn.question = question
                    catalog = _lookup(args)
                    ask(turn, catalog, session_ask=session_ask, previous=previous)
                    if turn.task:
                        previous = turn.task
            except EOFError:
                return 0
            except (ScriptChanged, QuestionError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
            question = None


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "ask":
            _configure_llama(args)
            if args.session:
                return _session(args)
        catalog = _lookup(args)
        if args.action == "catalog":
            _list(catalog, args.search or "")
            return 0
        return ask(args, catalog)
    except CatalogError as exc:
        print(f"Catalog lookup failed. {exc}", file=sys.stderr)
    except (LlamaError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    except OSError:
        print("Cannot access local files. Check the checkout and private queue.", file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print("Clarification stopped. No analysis was launched.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
