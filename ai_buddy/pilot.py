"""The questions with extra guidance. The script and its settings are always the ones in the SNPs_buddy folder."""

from dataclasses import dataclass
from pathlib import Path
import re
from shlex import join

from .catalog import COHORT, PILOT, version
from .library import Catalog, command, untouched
from .spider import IN_MEMORY, STREAM, Job


@dataclass(frozen=True)
class DepthRequest:
    """Counts are per VCF record, over samples, without other filters."""

    threshold: int
    missing: str
    denominator: str

    def __post_init__(self):
        if type(self.threshold) is not int or self.threshold < 1:
            raise ValueError("Use a whole number of 1 or more reads.")
        if self.missing not in ("ignore", "low") or self.denominator not in ("all", "observed"):
            raise ValueError("Specify how missing depths affect the count and denominator.")
        if self.missing == "low" and self.denominator == "observed":
            raise ValueError("A missing depth that counts as low also has to be in the total. Use --denominator all.")

    def differences(self) -> list[str]:
        differences = []
        if self.missing != "ignore":
            differences.append("Samples without a depth would count as low. The script does not count them.")
        if self.denominator != "all":
            differences.append("Samples without a depth would be left out of the percentage. The script divides by all samples.")
        return differences

    def text(self, empty: str | None = None) -> str:
        """The whole calculation, for the user and for a new script."""
        none = {"NA": "gives NA", "skip": "is left out of the table", "zero": "gives 0%"}.get(
            empty, "gives 0.00%" if self.missing == "ignore" else "gives 100.00%")
        return (f"It counts samples with fewer than {self.threshold} reads (FORMAT/DP < {self.threshold}). A missing depth "
                f"{'counts' if self.missing == 'low' else 'does not count'} as low. The percentage divides by "
                f"{'all samples' if self.denominator == 'all' else 'the samples with a depth'}. A site where no sample has a "
                f"depth {none}.")

    def example(self) -> str:
        count = sum(dp < self.threshold for dp in (8, 10)) + (self.missing == "low")
        total = 3 if self.denominator == "all" else 2
        return f"Example: depths 8, 10 and missing give {count}/{total} = {100 * count / total:.2f}%."


EXAMPLE_VCF = "/path/to/demo.vcf"
_SAFE = re.compile(r"/[a-zA-Z0-9/_.+-]+")


def input_stem(vcf: str) -> tuple[str, str]:
    """The safe start of an output name, and the file type."""
    if not vcf.isprintable() or not vcf.startswith("/") or not vcf.endswith((".vcf", ".vcf.gz")):
        raise ValueError("Give the full path of your VCF, starting with / and ending in .vcf or .vcf.gz.")
    stem = Path(vcf).name.split(".", 1)[0]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", stem):
        stem = "input"
    return stem, ".vcf.gz" if vcf.endswith(".gz") else ".vcf"


def _details(catalog: Catalog, name: str) -> list[str]:
    script = catalog.scripts[name]
    text = re.sub(r"(?s)(?:Example[^\n]*:\n\n)?```.*?```\n*", "", script.section).strip()
    return [f"\nScript version — {version(catalog.repo, name)}", f"The SNPs_buddy README says about {name}\n", text, ""]


def recommend(catalog: Catalog, request: DepthRequest, vcf: str | None, *,
              empty: str | None = None, job: Job = STREAM, details: bool = False) -> tuple[str, bool]:
    if empty is not None and (request.denominator != "observed" or empty not in ("NA", "skip", "zero")):
        raise ValueError("Use --empty only with --denominator observed.")
    script, path = catalog.scripts[PILOT], EXAMPLE_VCF if vcf is None else vcf
    stem, suffix = input_stem(path)
    chosen = request.text(empty)
    if differences := request.differences():
        return "\n".join([f"\nNo script does exactly this yet. {PILOT} comes closest, but there is a difference.",
                          *(f"- {reason}" for reason in differences), "", "What you asked for.", chosen, request.example(), "",
                          "To use the script as it is, start again and answer no and all, or use --missing ignore "
                          "--denominator all."]), False
    setup = []
    if not _SAFE.fullmatch(path) or Path(path).name.split(".", 1)[0] != stem:
        # The output name comes from the input name, and a workflow can use a path without quotes.
        setup = [join(["ln", "-s", "--", path, stem + suffix]) + " &&"]
        path = stem + suffix
    # Another cutoff than the default becomes part of the output name.
    default = str(request.threshold) == script.option("min_dp").default
    added = re.search(r"`(\.\w+?)<N>`", script.section)
    table = f"{stem}.low_dp_counts{'' if default else added[1] + str(request.threshold) if added else '.*'}.tsv"
    result = [f"Result: {table}, without a header line. The columns are chromosome, position, number of low samples and "
              "their percentage of all samples."]
    text = [
        f"\n{PILOT} counts the samples with fewer than {request.threshold} reads at each site.",
        command(catalog.repo, script, {"vcf": path, "min_dp": str(request.threshold)}, job, setup=setup, result=result,
                details=details, warnings=[
                    "A sample without a depth does not count as low, but stays in the percentage. A site without any depth "
                    "gives 0.00%.",
                    *([f"Replace {EXAMPLE_VCF} in the command with the full path of your VCF."] if vcf is None else [])],
                notes=filter(None, [untouched(script)])),
    ]
    if details:
        text += [
            *_details(catalog, PILOT), chosen, request.example(),
            "The name before the first dot becomes the output name, so demo.vcf and demo.filtered.vcf "
            "both give demo.low_dp_counts.tsv. Use a folder for each.",
            "Compare the first rows with the depths in the VCF.",
            f"head -n 3 -- {table}",
            join(["bcftools", "query", "-f", r"%CHROM\t%POS[\t%DP]\n", vcf or EXAMPLE_VCF]) + " | head -n 3",
        ]
    return "\n".join(text), True


def check_cohorts(cohorts: list[str]):
    seen = set()
    for item in cohorts:
        name, _, path = item.partition("=")
        if not path.startswith("/") or not path.isprintable():
            raise ValueError("Give each group as NAME=/full/path.tsv, such as Cases=/path/to/cases.tsv.")
        # The upstream script uses each name as a dictionary key and joins pairs
        # with '_vs_', so ambiguous labels can silently alias different results.
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name) or "_vs_" in name + "_" or name in seen:
            raise ValueError("Use unique group names that start with a letter or digit. "
                             "Allow letters, digits, dot, dash or underscore. Avoid '_vs_' and trailing '_vs'.")
        seen.add(name)


def recommend_cohort(catalog: Catalog, vcf: str, cohorts: list[str], *, sample_column: int, has_header: bool,
                     min_dp: int, job: Job = IN_MEMORY, details: bool = False) -> str:
    """The table of the cohort script, with explicit matching and filtering rules."""
    if not vcf or not cohorts:
        raise ValueError("Give a VCF and at least one group.")
    input_stem(vcf)  # Validate the path without opening or resolving it.
    check_cohorts(cohorts)
    if type(sample_column) is not int or sample_column < 1 or type(has_header) is not bool:
        raise ValueError("Give the number of the column with sample names, and whether the first line holds column names.")
    if type(min_dp) is not int or min_dp < 0:
        raise ValueError("Use 0 or a higher number for the minimum depth. 0 uses every genotype.")
    script = catalog.scripts[COHORT]
    values = {"vcf": vcf, "cohort": cohorts, "sample_column": str(sample_column),
              "has_header": "yes" if has_header else "no", "min_dp": str(min_dp), "output": "cohort_af.tsv"}
    result = ["Result: cohort_af.tsv with one row per SNP allele. It has the allele frequency (0 to 1) and percentage of "
              "missing samples per group, and an odds ratio and Fisher p-value per pair of groups."]
    text = [
        f"\n{COHORT} compares allele frequencies between the groups, "
        + (f"using genotypes with at least {min_dp} reads." if min_dp else "without a depth filter."),
        command(catalog.repo, script, values, job, result=result, details=details, warnings=[
            "The script does not look at the FILTER column. Start from a filtered VCF.",
            "A genotype with an allele that the site does not have, such as 0/2 with one ALT, is counted wrongly.",
            "p-values below about 1e-10 can be far too large. Calculate those again from the allele counts.",
        ], notes=filter(None, [untouched(script)])),
    ]
    if details:
        pairs = len(cohorts) * (len(cohorts) - 1) // 2
        text += [
            *_details(catalog, COHORT),
            f"Require FORMAT/DP on every record. Missing DP or depth below {min_dp} reads makes a GT unusable."
            if min_dp else "No depth filter. A complete GT counts even when DP is missing.",
            f"Sample names are matched exactly, without spaces around them, in column {sample_column} (1-based), "
            + ("skipping the first row of each list." if has_header else "using the first row too."),
            "Duplicate names within a list and names absent from the VCF are ignored. "
            "Each group needs a match. Check each pair for overlapping samples yourself.",
            f"Memory check for {len(cohorts)} cohorts — {pairs} pairwise comparisons per output row. "
            "Plot data accumulate even for TSV-only runs.",
            "AF divides ALT copies by called alleles. Other alleles count against that ALT. "
            "Missingness divides unusable samples by matched samples. Undefined estimates use NA.",
            "For synthetic passing genotypes 0/1 and 1/1 plus one missing call, expect AF 3/4 = 0.75 "
            "and 33.33% missingness.",
            "head -n 4 -- cohort_af.tsv",
        ]
    return "\n".join(text)
