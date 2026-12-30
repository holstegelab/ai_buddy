"""One fixed new-script request. Reusable analysis code belongs in SNPs_buddy."""

from dataclasses import dataclass
from pathlib import Path
from shlex import join

from .catalog import CARRIER, CARRIER_NOTES, Catalog, CatalogError, ENV_FILE
from .pilot import _export


@dataclass(frozen=True)
class CarrierRequest:
    ploidy: str
    missing_gt: str

    def __post_init__(self):
        if self.ploidy != "diploid" or self.missing_gt != "exclude":
            raise ValueError("Confirm diploid genotypes and exclusion of incomplete calls.")

    def differences(self, catalog: Catalog) -> list[str]:
        entry = catalog.scripts.get(CARRIER)
        if entry is not None:
            if entry.get("task") != "carriers" or entry.get("match") != MATCH:
                raise CatalogError("Check the existing carrier command and assumptions manually.")
            return []
        return ["No reviewed command counts distinct diploid carriers per alternate allele."]

    def spec(self) -> dict:
        return {"task": "carriers", "input": "plain multi-sample VCF", **MATCH,
                "script": CARRIER, "notes": CARRIER_NOTES, "tool": "Python 3.11 and bcftools query",
                "output": "headered TSV, CHROM POS REF ALT carriers"}


MATCH = {"ploidy": "diploid", "missing_gt": "exclude", "field": "FORMAT/GT",
         "unit": "individuals per record and ALT", "scope": "whole",
         "filters": "none", "count": "once per sample per ALT"}
EXAMPLE = ("Synthetic diploid GTs 0/1, 1/1, 1/2 and ./. give three carriers of allele 1 "
           "and one of allele 2. A homozygote counts once.")
PURPOSE = ("Plain multi-sample VCF, one row per record and alternate allele. Count distinct "
           "carriers once per ALT using complete diploid FORMAT/GT, phased or unphased. "
           "Exclude missing and partial genotypes. No other filters or sample subsets")


def prompt() -> str:
    return (
        "Return only one new-file unified diff, starting --- /dev/null then +++ b/carrier_counts.py. "
        "Create a small Python 3.11 argparse script. No other files or dependencies. "
        "Command: python carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv. "
        "Stream a plain multi-sample VCF using bcftools query as argv without a shell. "
        "No filters. Keep each VCF record and ALT in input order. Skip records with no ALT. "
        "Headered TSV: CHROM POS REF ALT carriers, tab separated. POS is 1-based. "
        "Count a sample once for each ALT present in complete diploid FORMAT/GT. "
        "Accept / and |. Exclude missing or partial calls. Reject called non-diploid GTs "
        "with a clear error mentioning diploid. Reject out-of-range allele indices and inputs "
        "without a FORMAT/GT declaration. Name the invalid allele or missing GT in the diagnostic. "
        "Preserve input and refuse existing outputs with an explanation. "
        "On error do not publish partial results. A header-only VCF yields only the header. "
        "Synthetic chr1 101 A C,G calls 0/1 1/1 1/2 ./. yield rows chr1 101 A C 3 and chr1 101 A G 1. "
        "For chr1 102 T C calls 1|0 0/. ./1 0/0 expect chr1 102 T C 1.\n"
    )


def commands(git_dir: Path, revision: str, vcf: str | None) -> str:
    if vcf is not None and (not vcf.isprintable() or not vcf.startswith("/") or not vcf.endswith(".vcf")):
        raise ValueError("Use an absolute plain .vcf path without control characters.")
    link = (join(["ln", "-s", "--", vcf, "demo.vcf"]) if vcf else
            'IFS= read -r -p "Absolute plain VCF path? " vcf && [[ "$vcf" == /*.vcf ]] && '
            'ln -s -- "$vcf" demo.vcf')
    return "\n".join([
        "Run these steps yourself in one Bash shell. Stop if any step fails.",
        "Start in a writable parent directory. Use a fresh directory for every result.",
        *_export(git_dir, revision, CARRIER), link + " &&", "pwd",
        "\nCreate the existing environment once if missing, then activate it.",
        join(["conda", "env", "create", "-f", ENV_FILE]), "conda activate snp_buddies_env",
        "Use Python 3.11 and bcftools. This command streams every VCF record once.",
        "python -I -B carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv",
        "\nExpected file in the new working directory — demo.carriers.tsv",
        "TSV header — CHROM, POS (1-based), REF, ALT, carriers (distinct sample columns).",
        "Supply one sample column per individual. Multiple columns from one person are counted separately.",
        "No ALT gives no row. Compare a row with the distinct samples carrying that ALT.",
        "head -n 4 -- demo.carriers.tsv",
        join(["bcftools", "query", "-f", r"%CHROM\t%POS\t%REF\t%ALT[\t%GT]\n",
              "demo.vcf"]) + " | head -n 3",
    ])
