"""Draft checked, public-facing notes for the exact workflow under review."""

from dataclasses import dataclass
import json
from pathlib import Path
import re

from . import carrier_checks as carriers
from .branch import Branch
from .catalog import CARRIER, PILOT
from .llama import LlamaError, agent_reply
from .review import ENV_BLOB, EXPECTED, Review, ReviewError, VCF


class DocumentationError(Exception):
    pass


@dataclass(frozen=True)
class Notes:
    commit: str
    text: str


# The agent orders IDs. Only these local explanations enter public Markdown.
DECISIONS = (
    ("One row per VCF record", "A position can occur more than once.",
     "Both records at chr1 position 103 survive. An ALT list stays on one row."),
    ("Use FORMAT/DP < 10 reads", "Depth belongs to a sample at a record.",
     "A depth of 0 counts as low. A depth of 10 does not."),
    ("Apply no genotype or quality filters", "The question asks about sample depth alone.",
     "An uncalled GT with DP 0 still contributes to the count."),
    ("Exclude missing depths from the low count", "A missing DP gives no evidence of low coverage.",
     "For 8, 10, . the numerator is 1 under both definitions."),
    ("Default to all samples", "Preserve the original all-sample summary.",
     "For 8, 10, . the result is 1/3 or 33.33%."),
    ("Opt in to observed depth", "Only samples with reported depth can be evaluated.",
     "Recompute the denominator per record. For 8, 10, . the result becomes 1/2 or 50.00%."),
    ("Use NA for a zero observed denominator", "A fraction with no observations is undefined.",
     "An all-missing record keeps its row and count of 0. The default still reports 0.00%."),
    ("Use whole-file mode", "Region mode can force compression beside the input and uses a fixed temporary file.",
     "The command scans every record. The observed option rejects a region."),
    ("Use a fresh directory and simple file names", "The workflow takes the segment before the first dot "
     "and interpolates file names into shell commands.", "A short alias avoids shell expansion and output collisions."),
)
DEPTH_ROWS = {f"D{i}": row for i, row in enumerate(DECISIONS, 1)}
ORDER = (
    "List supported decision IDs in decision_ids, most important first. "
    "List unsupported or uncertain IDs in unresolved_ids for human review, or [] if none. "
    "Include each supplied ID exactly once across the two arrays. Return no prose.\n"
)


def _prompt(code: str) -> str:
    return (
        "Prepare public usage notes for low_dp_counts.smk. Check the workflow and the synthetic "
        "VCF. Return one JSON object with default, empty, expected, decision_ids and unresolved_ids. "
        "default is the denominator used if omitted. empty is the observed percentage when all "
        "depths are missing. expected must hold the complete all and observed TSV strings with "
        "final newlines. "
        + ORDER
        + json.dumps({"workflow": code, "synthetic_vcf": VCF, "tables": EXPECTED,
                      "decision_rows": DEPTH_ROWS})
    )


def _render(digest: str, rows: list[str]) -> str:
    decisions = "\n".join(rows)
    return f"""# Low-depth sample counts per VCF record

Use `low_dp_counts.smk` with a multi-sample VCF containing per-sample `FORMAT/DP` in reads.
The default divides by all samples. Choose `denominator=observed` to divide by samples
with reported depth. Unknown denominator values are rejected.

## What changes the result

| Choice | Reason | Effect |
|---|---|---|
{decisions}

## Set up a fresh working directory

Start in a writable directory outside the checkout. Use Bash. Supply the absolute
path to a checkout at the tested revision. Stop on any error or checksum mismatch.
The commands export the committed workflow and environment without editing the checkout.

```bash
IFS= read -r -p "Absolute path to the tested checkout? " repo &&
[[ "$repo" == /* ]] &&
revision=$(git --no-replace-objects -C "$repo" rev-parse --verify HEAD) &&
test "$(git --no-replace-objects -C "$repo" rev-parse --verify "$revision:envs/snp_buddies.yaml")" = "{ENV_BLOB}" &&
work=$(mktemp -d ./low_dp.XXXXXXXX) &&
cd -- "$work" &&
mkdir envs &&
git --no-replace-objects -C "$repo" cat-file blob "$revision:low_dp_counts.smk" > low_dp_counts.smk &&
git --no-replace-objects -C "$repo" cat-file blob "$revision:envs/snp_buddies.yaml" > envs/snp_buddies.yaml &&
printf '%s  %s\\n' '{digest}' low_dp_counts.smk | sha256sum --check -
```

Create the conda environment once with `conda env create -f envs/snp_buddies.yaml`.
Activate it with `conda activate snp_buddies_env`. Use Snakemake 7, bcftools 1.17 and awk.

## Reproduce the synthetic example

Create an invented VCF in the fresh directory. Choose one definition per directory.
To compare both, repeat the setup and example in a second fresh directory.
Both definitions write `demo.low_dp_counts.tsv`. Reusing an output can hide a change.

```bash
cat > demo.vcf <<'VCF'
{VCF}VCF
```

Run the dry run for your definition first. Check that the input and target are correct
before the full run. Each table is a headerless TSV in the working directory.
Columns are CHROM, POS (1-based), number of low-depth samples and percentage
with two decimals or NA.

### Default all samples

```bash
snakemake --cores 1 --snakefile low_dp_counts.smk --dry-run demo.low_dp_counts.tsv --config vcf=demo.vcf
```

```bash
snakemake --cores 1 --snakefile low_dp_counts.smk demo.low_dp_counts.tsv --config vcf=demo.vcf
head -n 4 -- demo.low_dp_counts.tsv
```

Expected synthetic results for all samples

```text
{EXPECTED["all"]}```

### Observed depths

```bash
snakemake --cores 1 --snakefile low_dp_counts.smk --dry-run demo.low_dp_counts.tsv --config vcf=demo.vcf denominator=observed
```

```bash
snakemake --cores 1 --snakefile low_dp_counts.smk demo.low_dp_counts.tsv --config vcf=demo.vcf denominator=observed
head -n 4 -- demo.low_dp_counts.tsv
```

Expected synthetic results for reported depths

```text
{EXPECTED["observed"]}```

## Use your own VCF

Start again in a fresh directory. In place of the invented VCF, link an
uncompressed multi-sample VCF. Paste the absolute path at the prompt.

```bash
IFS= read -r -p "Absolute path to the input VCF? " vcf &&
[[ "$vcf" == /*.vcf ]] &&
ln -s -- "$vcf" demo.vcf
```

Run only the dry run and command for the definition you chose. Each full run
reads the entire VCF once. Check a record by counting depths below 10 and
dividing by the chosen number of samples. The synthetic percentages above
describe only the invented records.
"""


CARRIER_DECISIONS = (
    ("One row per VCF record and ALT", "Different alleles can share a position.",
     "Follow input order and skip records without an alternate allele."),
    ("Count distinct carriers", "The unit is a person carrying the allele.",
     "One 1/1 genotype contributes one carrier. A 1/2 genotype contributes once to each ALT."),
    ("Use complete diploid FORMAT/GT", "Both alleles must be known to apply this counting rule.",
     "Exclude partial or missing calls. Reject complete calls of other ploidies."),
    ("Ignore phase and apply no filters", "Only the presence of the ALT matters.",
     "1|0 and 0/1 count equally, without depth or quality thresholds."),
    ("Stream bcftools query", "VCFs can exceed available memory.",
     "Read the whole input once, keeping only the current record in memory."),
    ("Require a fresh output", "Protect the input and existing results.",
     "A pre-existing path or invalid input stops the command without publishing a partial table."),
)
CARRIER_ROWS = {f"C{i}": row for i, row in enumerate(CARRIER_DECISIONS, 1)}


def _carrier_prompt(code: str) -> str:
    return (
        "Prepare public notes for carrier_counts.py. Check the command and derive the headered "
        "TSV for this VCF. Return one JSON object with expected (complete TSV including final "
        "newline), decision_ids and unresolved_ids. "
        + ORDER
        + json.dumps({"script": code, "synthetic_vcf": carriers.VCF, "decision_rows": CARRIER_ROWS})
    )


def _render_carriers(digest: str, rows: list[str]) -> str:
    decisions = "\n".join(rows)
    return f"""# Count diploid carriers per alternate allele

Use a plain multi-sample VCF with FORMAT/GT declared in its header. Each
output row represents one alternate allele in one input record. Treat each
sample column as one individual. Multiple columns from the same person are
not combined. Count a sample once for each ALT it carries. Complete calls
with invalid allele indices or ploidy other than two stop the command.

| Choice | Reason | Effect |
|---|---|---|
{decisions}

## Set up the command

Use Bash in a writable directory outside the tested checkout. Give the absolute
path to that checkout at the prompt. Stop on any error or checksum mismatch.

```bash
IFS= read -r -p "Absolute path to the tested checkout? " repo &&
[[ "$repo" == /* ]] &&
revision=$(git --no-replace-objects -C "$repo" rev-parse --verify HEAD) &&
test "$(git --no-replace-objects -C "$repo" rev-parse --verify "$revision:envs/snp_buddies.yaml")" = "{ENV_BLOB}" &&
work=$(mktemp -d ./carriers.XXXXXXXX) &&
cd -- "$work" &&
mkdir envs &&
git --no-replace-objects -C "$repo" cat-file blob "$revision:carrier_counts.py" > carrier_counts.py &&
git --no-replace-objects -C "$repo" cat-file blob "$revision:envs/snp_buddies.yaml" > envs/snp_buddies.yaml &&
printf '%s  %s\\n' '{digest}' carrier_counts.py | sha256sum --check -
```

Create the existing conda environment once with `conda env create -f envs/snp_buddies.yaml`.
Activate it with `conda activate snp_buddies_env`. Use Python 3.11 and bcftools 1.17.

## Reproduce the synthetic example

Create this invented VCF in the new directory.

```bash
cat > demo.vcf <<'VCF'
{carriers.VCF}VCF
python -I -B carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv
head -n 7 -- demo.carriers.tsv
```

Expected tab-separated table

```text
{carriers.TABLE}```

CHROM is the sequence name. POS is 1-based. REF and ALT show the reference
and one alternate allele. The carriers column counts individuals. In the first
record, 0/1, 1/1 and 1/2 each carry C. Only 1/2 carries G. Both records at
position 102 keep their own rows. If no GT is reported for a record, each
listed ALT has zero carriers. A header-only input returns only the TSV header.

## Use your own VCF

Repeat the setup in a fresh directory. Instead of creating the example VCF,
link a plain VCF and run the command below. Read the first records to check
the count against the number of people with the ALT in a complete call.

```bash
IFS= read -r -p "Absolute plain VCF path? " vcf &&
[[ "$vcf" == /*.vcf ]] &&
ln -s -- "$vcf" demo.vcf &&
python -I -B carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv
head -n 4 -- demo.carriers.tsv
bcftools query -f '%CHROM\\t%POS\\t%REF\\t%ALT[\\t%GT]\\n' demo.vcf | head -n 3
```
"""


def _row(parts) -> str:
    return "| " + " | ".join(part.replace("|", r"\|") for part in parts) + " |"


def validate_notes(text: str, digest: str, *, script: str = PILOT) -> None:
    """Check all public text, including commands and expected tables, against this code."""
    if (not isinstance(text, str) or len(text) > 16384 or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise DocumentationError("Invalid documentation or source digest.")
    if script not in (PILOT, CARRIER):
        raise DocumentationError("Unknown documentation target.")
    decisions, render = ((CARRIER_DECISIONS, _render_carriers) if script == CARRIER
                         else (DECISIONS, _render))
    allowed = [_row(parts) for parts in decisions]
    rows = [line for line in text.splitlines() if line in allowed]
    if sorted(rows) != sorted(allowed) or text != render(digest, rows):
        raise DocumentationError("Recheck the documentation against the current workflow and synthetic results.")


def _compose(digest: str, reply: dict, *, script: str = PILOT) -> str:
    if script == CARRIER:
        rows, render = CARRIER_ROWS, _render_carriers
        required = {"expected": carriers.TABLE}
    else:
        rows, render = DEPTH_ROWS, _render
        required = {"default": "all", "empty": "NA", "expected": EXPECTED}
    if (type(reply) is not dict or set(reply) != required.keys() | {"decision_ids", "unresolved_ids"}
            or any(reply[key] != value for key, value in required.items())
            or reply["unresolved_ids"] != []):
        raise DocumentationError("Unverified interpretation or example. Ask a bioinformatician to check it.")
    order = reply["decision_ids"]
    if (type(order) is not list or len(order) != len(rows)
            or any(type(item) is not str for item in order) or set(order) != rows.keys()):
        raise DocumentationError("Each reviewed decision ID must appear exactly once.")
    text = render(digest, [_row(rows[item]) for item in order])
    validate_notes(text, digest, script=script)
    return text


def draft_notes(branch: Branch, report: Review, *, model: Path, runtime: Path,
                threads: int = 4, timeout: float = 120, gpu_layers: int = 0) -> Notes:
    """Use a fresh local session. Only the publisher may update the branch."""
    if type(report) is not Review or report.observed != (carriers.EXPECTED if branch.new_file else EXPECTED):
        raise ReviewError("Documentation needs the tested tables.")
    report.require_current(branch)
    code = branch.file(report.commit, branch.script)
    prompt = _carrier_prompt(code) if branch.new_file else _prompt(code)
    try:
        reply = agent_reply("documentation", prompt, model=model, runtime=runtime,
                            threads=threads, timeout=timeout, gpu_layers=gpu_layers)
    except LlamaError:
        raise DocumentationError("Local documentation session unavailable or malformed.") from None
    text = _compose(report.digest, reply, script=branch.script)
    report.require_current(branch)
    return Notes(report.commit, text)
