"""Biological matching and display-only commands for reviewed workflows."""

from dataclasses import dataclass
from pathlib import Path
import re
from shlex import join, quote

from .catalog import CARRIER, COHORT, Catalog, ENV_FILE, PILOT


@dataclass(frozen=True)
class DepthRequest:
    """Counts are per VCF record, over samples, without other filters."""

    threshold: int
    missing: str
    denominator: str

    def __post_init__(self):
        if type(self.threshold) is not int or self.threshold < 1:
            raise ValueError("Use a positive integer threshold in reads.")
        if self.missing not in ("ignore", "low") or self.denominator not in ("all", "observed"):
            raise ValueError("Specify how missing depths affect the count and denominator.")
        if self.missing == "low" and self.denominator == "observed":
            raise ValueError("Counting missing DP as low requires including it in the denominator.")

    def differences(self, catalog: Catalog, *, empty: str | None = None) -> list[str]:
        match = catalog.scripts[PILOT]["match"]
        differences = []
        if self.threshold != match["threshold"]:
            differences.append(f"the requested threshold is {self.threshold}, the workflow uses < 10")
        if self.missing != match["missing"]:
            differences.append("missing DP would count as low, the workflow ignores it in the numerator")
        if self.denominator != match["denominator"]:
            if catalog.scripts[PILOT].get("observed") == {"empty": "NA"}:
                if empty != "NA":
                    differences.append("the reviewed observed mode uses NA when all depths are missing")
            else:
                differences.append("the denominator should exclude missing DP, the workflow includes every sample")
        return differences

    def example(self) -> str:
        count = sum(dp < self.threshold for dp in (8, 10)) + (self.missing == "low")
        total = 3 if self.denominator == "all" else 2
        return f"Expected for synthetic depths 8, 10, . only — {count}/{total} = {100 * count / total:.2f}%."


def _input_names(vcf: str | None) -> tuple[str, str, str]:
    source = "/path/to/demo.vcf" if vcf is None else vcf
    if not source.isprintable() or not source.startswith("/") or not source.endswith((".vcf", ".vcf.gz")):
        raise ValueError("Use an absolute .vcf or .vcf.gz path without control characters.")
    # Snakemake interpolates the config path and output unquoted in its own
    # shell. Quoting the outer snakemake command alone cannot protect them.
    stem = Path(source).name.split(".", 1)[0]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", stem):
        stem = "input"
    alias = stem + (".vcf.gz" if source.endswith(".gz") else ".vcf")
    return source, alias, f"{stem}.low_dp_counts.tsv"


def _export(git_dir: Path, revision: str, workflow: str) -> list[str]:
    """Keep the caller's checkout out of the generated working directory."""
    if not str(git_dir).isprintable() or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Supply a printable Git directory and exact commit.")
    lines = []
    directory = quote(str(git_dir))
    if not git_dir.is_absolute():
        # A newly fetched provisional repository may be relative to the parent.
        lines.append(f'git_dir="$PWD"/{directory} &&')
        directory = '"$git_dir"'
    prefix = {PILOT: "low_dp", COHORT: "cohort_af", CARRIER: "carriers"}[workflow]
    lines.extend([f'work=$(mktemp -d ./{prefix}.XXXXXXXX) &&', 'cd -- "$work" &&'])
    files = [workflow]
    if workflow in (PILOT, CARRIER):
        lines.append("mkdir envs &&")
        files.append(ENV_FILE)
    for name in files:
        lines.append(f"git --no-replace-objects --git-dir {directory} cat-file blob "
                     f"{revision}:{name} > {name} &&")
    return lines


def commands(repo: Path, revision: str, vcf: str | None, *, git_dir: Path | None = None,
             observed: bool = False) -> str:
    """Display a pinned two-file export. Do not access the proposed VCF."""
    source, alias, output = _input_names(vcf)
    if git_dir is None and not repo.is_absolute():
        raise ValueError("Supply an absolute checkout path.")
    snake = ["snakemake", "--cores", "1", "--snakefile", PILOT]
    target = [output, "--config", f"vcf={alias}"]
    if observed:
        target.append("denominator=observed")
    lines = [
        "Run these steps yourself in one Bash shell. Stop if any step fails.",
        "Start in a writable parent directory. Use a fresh directory to prevent first-dot name collisions.",
    ]
    link = join(["ln", "-s", "--", source, alias])
    if vcf is None:
        lines.append("Input required. At the Bash prompt paste an absolute path such as /path/to/demo.vcf.")
        if git_dir is None and not observed:
            lines.append("Alternatively rerun ask with --vcf and a quoted absolute path.")
        link = ('IFS= read -r -p "Absolute VCF path? " vcf && [[ "$vcf" == /* ]] && '
                'ln -s -- "$vcf" demo.vcf')
    lines.extend([
        *_export(git_dir or repo / ".git", revision, PILOT),
        link + " &&",
        "pwd",
        "\nCreate the workflow environment once if missing, then activate it.",
        join(["conda", "env", "create", "-f", ENV_FILE]),
        "conda activate snp_buddies_env",
        "\nDry run first, targeting this table only.",
        join([*snake, "--dry-run", *target]),
        "\nAfter inspecting the dry run, scan the whole VCF once.",
        join([*snake, *target]),
        f"\nExpected file in the new working directory — {output}",
        "Headerless tab-separated columns — CHROM, POS (1-based), low-depth sample count, percent.",
        "Check the first records. Compare a count divided by the chosen denominator with the percentage.",
        join(["head", "-n", "3", "--", output]),
        join(["bcftools", "query", "-f", r"%CHROM\t%POS[\t%DP]\n", alias]) + " | head -n 3",
    ])
    return "\n".join(lines)


def recommend(catalog: Catalog, request: DepthRequest, vcf: str | None, *,
              empty: str | None = None) -> tuple[str, bool]:
    pilot = catalog.scripts[PILOT]
    if empty is not None and (request.denominator != "observed" or empty not in ("NA", "skip", "zero")):
        raise ValueError("Use NA, skip or zero only for an observed-depth denominator.")
    differences = request.differences(catalog, empty=empty)
    lines = [
        f"Reviewed main — {PILOT} at {catalog.revision}",
        f"Whole VCF, FORMAT/DP < {request.threshold} reads. Missing DP in numerator = {request.missing}. "
        f"Denominator = {request.denominator}.",
        request.example(),
    ]
    if differences:
        # A proposed change must target the same supported input as a match.
        _input_names(vcf)
        lines.append("No exact match in the reviewed catalog. The closest workflow differs.")
        lines.extend(f"- {reason}." for reason in differences)
        if empty is not None:
            lines.append(f"Requested policy when no DP is reported — {empty}.")
        elif request.denominator == "observed":
            lines.append("Clarify what to report when all DP values are missing before requesting a change.")
        lines.append("No paid call made.")
    else:
        lines.extend([
            pilot["assumptions"], pilot["environment"], pilot["side_effects"],
            ("Missing DP is excluded from the count and denominator. All missing gives NA."
             if request.denominator == "observed" else
             "Missing DP is never low and stays in the denominator. All missing gives 0.00%."),
            "Avoid region mode. Only a safe local link name enters the workflow.",
            commands(catalog.repo, catalog.revision, vcf, observed=request.denominator == "observed"),
        ])
    return "\n".join(lines), not differences


def recommend_cohort(catalog: Catalog, vcf: str, cohorts: list[str], *,
                     sample_column: int, has_header: bool, min_dp: int) -> str:
    """Format the reviewed TSV-only interface with explicit matching and filtering rules."""
    if not vcf or not cohorts:
        raise ValueError("Provide a VCF and at least one cohort manifest.")
    _input_names(vcf)  # Validate the path without opening or resolving it.
    if type(sample_column) is not int or sample_column < 1 or type(has_header) is not bool:
        raise ValueError("Choose a 1-based sample ID column and whether the manifests have a header.")
    if type(min_dp) is not int or min_dp < 0:
        raise ValueError("Set a non-negative minimum depth. Use 0 to disable filtering.")
    entry = catalog.scripts[COHORT]
    args = ["python", "-I", "-B", COHORT, "--vcf", vcf]
    seen = set()
    for item in cohorts:
        name, _, path = item.partition("=")
        if not path.startswith("/") or not path.isprintable():
            raise ValueError("Use --cohort NAME=/absolute/path/to/manifest.tsv without control characters.")
        # The upstream script uses each name as a dictionary key and joins pairs
        # with '_vs_', so ambiguous labels can silently alias different results.
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name) or "_vs_" in name + "_" or name in seen:
            raise ValueError("Use unique cohort labels starting with a letter or digit. "
                             "Allow letters, digits, dot, dash or underscore. Avoid '_vs_' and trailing '_vs'.")
        seen.add(name)
        args.extend(["--cohort", item])
    args.extend(["--sample-column", str(sample_column), "--min-dp", str(min_dp), "--output", "cohort_af.tsv"])
    if has_header:
        args.append("--has-header")
    depth = (f"Require FORMAT/DP on every record. Missing DP or depth below {min_dp} reads makes a GT unusable."
             if min_dp else "No depth filter. A complete GT counts even when DP is missing.")
    pairs = len(seen) * (len(seen) - 1) // 2
    return "\n".join([
        f"Reviewed main — {COHORT} at {catalog.revision}",
        entry["assumptions"], depth,
        f"Trim manifest whitespace and match IDs exactly in column {sample_column} (1-based), "
        + ("skipping the first row in each manifest." if has_header else "without skipping a header."),
        "Duplicate IDs within a manifest and IDs absent from the VCF are ignored. "
        "Each cohort needs a match. Check each pair for overlapping samples yourself.",
        "Manual review required for invalid genotypes or very small Fisher p-values. "
        "Validate that each GT index is between 0 and the number of ALT alleles before using these results. "
        "At a one-ALT site this version can count 0/2 as two called alleles with AF 0. "
        "Independently recompute extreme Fisher tails from allele counts. The absolute tolerance can inflate them.",
        f"Memory check for {len(seen)} cohorts — {pairs} pairwise comparisons per output row. "
        "Plot data accumulate even for TSV-only runs. A late error can leave a partial table. "
        "Check the exit status before using the output.",
        entry["side_effects"],
        "Use Python 3.10+ in the assistant environment. Run in one Bash shell from a writable directory. "
        "Stop if any step fails.",
        "conda activate ai_buddy",
        *_export(catalog.repo / ".git", catalog.revision, COHORT),
        "pwd", join(args),
        "\nExpected in the new working directory — cohort_af.tsv",
        entry["output"],
        "AF divides ALT copies by called alleles. Other alleles count against that ALT. "
        "Missingness divides unusable samples by matched samples. Undefined estimates use NA.",
        "Inspect the first rows and check a known site. For synthetic passing genotypes "
        "0/1 and 1/1 plus one missing call, expect AF 3/4 = 0.75 and 33.33% missingness.",
        "head -n 4 -- cohort_af.tsv",
    ])
