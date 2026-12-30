# ai_buddy

Ask a question about a genetic analysis and check whether a reviewed
[SNPs_buddy](https://github.com/holstegelab/SNPs_buddy) script answers it.
**You run the analysis.** The assistant prepares commands for you to inspect.
It never submits jobs or runs a workflow on your files.

The [original pilot catalog](tests/fixtures/pilot.yaml) prepares commands
for **per-record low depth** and **cohort allele frequencies**.
Three other scripts are listed for manual
inspection. You can also save a local request for a different depth
denominator or a new **carrier count** script. The `ask` command makes
no paid calls. The examples below use that revision. If your installed
catalog already includes a requested change, expect the reviewed
command and exit code 0 instead of a preview.

## Start locally

On Spider, choose [one CPU or GPU allocation](docs/local.md#2-optional-local-llama)
and keep Llama loaded for follow-up questions with `--session`.
Use `/quit` and then `exit` to release it. Size the analysis job
separately. The questionnaire below works without model weights.
For the [Spider workshop](docs/local.md#spider-workshop), check the
expected exit codes before presenting.

From the `ai_buddy` directory, with a local `SNPs_buddy` Git checkout
beside it, run the following in a conda shell.

```bash
conda env create -f environment.yml
conda activate ai_buddy
python -m ai_buddy catalog
```

Create the environment only once. If your checkout is elsewhere, add
`--repo "/path/to/SNPs_buddy"` with the actual directory to each
`catalog` or `ask` command. A stale or missing catalog stops lookup.

The assistant needs Python 3.10+, PyYAML 6+ and Git 2.30+. The separate
workflow environment is for running the suggested analysis. See the
[local setup and checks](docs/local.md) for details and offline tests.

## Ask a question

```bash
python -m ai_buddy ask "What percentage of samples have low depth at each site?"
```

By default a local questionnaire asks you to confirm the scope, cutoff,
missing-depth rule and denominator. For the reviewed workflow below,
answer `yes`, `10`, `ignore` and `all`. These choices mean one row per
record in a whole multi-sample VCF, with no sample subsets or additional
filters. To save those choices in a command, use

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator all --non-interactive
```

Add `--vcf '/path/to/demo.vcf'` with your own quoted absolute path for
copyable commands. If omitted, the printed Bash setup asks for a path
when you run it. Paste the absolute path without quotes at that prompt.
The assistant does not open the VCF. Inspect the printed commands and
try the separate Snakemake dry run before deciding whether to scan the file.
If the assistant detects a conflict with the selected calculation,
it asks for clarification and returns exit code 3 without preparing a
command or saving a request. Always check the
[scope and options](docs/local.md#3-match-the-question) yourself.

## What counts as low depth?

Suppose one record in `demo.vcf` has sample depths (`FORMAT/DP`) of
`8`, `10` and `.`. At a strict threshold of **less than 10 reads**, only
the first sample counts as low. The missing value changes the answer
depending on which samples you include in the denominator.

| Samples in denominator | Calculation | Expected percentage |
|---|---:|---:|
| All samples, including those without a depth | 1 / 3 | 33.33% |
| Only samples with a reported depth | 1 / 2 | 50.00% |

For the second definition, decide what to report when all depths are
missing. Use `--empty NA` to keep the record and mark the percentage as
undefined. Preview the proposed change locally with

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator observed --empty NA \
  --request-change --non-interactive
```

Expect 50.00% for the invented site, a specification without file paths
and exit code 4. The reviewed workflow cannot produce that percentage
under these assumptions. See [saving a request locally](docs/local.md#save-a-change-request)
before using the optional queue.

The [inspected workflow](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/low_dp_counts.smk)
answers the first question. It checks depth regardless of genotype or
quality flags. A missing genotype with depth 0 counts as low, while a
record with all depths missing gives 0.00% for this definition. It writes
one row per VCF record, so records at the same position can produce
separate rows.

For the invented site at `chr1`, position `101`, expect this line in
`demo.low_dp_counts.tsv` in the working directory.

```text
chr1	101	1	33.33%
```

The four tab-separated columns have no header. They give the contig,
1-based VCF position, number of low-depth samples and percentage of all
samples. This example predicts a result for the three synthetic depths.

Use a fresh directory for each whole-file run. The workflow takes the
part of the file name before the first dot, so `demo.vcf` and
`demo.filtered.vcf` can produce the same output name. Avoid region mode
on original files. It forces compression beside the input and uses a
fixed temporary file name.

## Compare allele frequencies across cohorts

Replace the example paths with absolute paths on the machine where you
will run the analysis. This example uses a filtered VCF and two tab-separated
sample lists with headers and sample IDs in column 2.

```bash
python -m ai_buddy ask --task cohort-af --vcf '/example/demo.vcf' \
  --cohort 'Cases=/example/a.tsv' --cohort 'Controls=/example/b.tsv' \
  --sample-column 2 --header yes --min-dp 30 --non-interactive
```

The [reviewed script](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/cohort_af_pvalues.py)
writes `cohort_af.tsv` in a fresh directory when you run the displayed
command. For genotypes `0/1` and `1/1` passing the depth filter plus one
missing call, expect allele frequency 3/4 = 0.75 and 33.33% missingness.
**Check the input genotypes and review very small Fisher p-values
independently.** The pinned script can miscount out-of-range allele
indices and overstate very small p-values. See [cohort checks and
limitations](docs/local.md#cohort-allele-frequencies) before comparing groups.

## Request counts of carriers per alternate allele

Suppose a site has two alternate alleles and the sample genotypes
are `0/1`, `1/1`, `1/2` and `./.`. **Three samples carry allele 1**
and **one carries allele 2**. The homozygote contributes one carrier
despite having two copies. The sample with `1/2` counts once for each
allele. The missing call is excluded. Each sample column counts
separately, so use one sample per person to count people.

```bash
python -m ai_buddy ask --task carriers --ploidy diploid \
  --missing-gt exclude --request-change --non-interactive
```

This previews a local request for a new script and returns exit code 4.
The pinned catalog has no exact match. Check the
[input rules and expected table](docs/local.md#carrier-counts) before
saving the request.

## After saving a request

Saving with `--queue` writes a private file on your machine. Use
[persistent storage and confirm dispatcher intake](docs/local.md#save-a-change-request)
before leaving Spider. Job scratch disappears when the allocation ends.
Keep the JSON file and full match key until the dispatcher confirms
receipt. The key alone cannot retrieve your file.

If a checked branch becomes available, use the
[provisional release instructions](docs/publication.md) for its exact
commit. A bioinformatician reviews the code and documentation before
merging. If the coordinator sends a replacement commit, check which
earlier results may need repeating.

## Rehearse the handoff offline

From the project root with `ai_buddy` active, run

```bash
python -m unittest discover -s tests -t .
```

The default suite uses invented inputs and fake services. It skips
the sandbox checks and can skip more if the sibling checkout is missing.
Before rollout, run the [full rehearsal](docs/handoff.md#run-offline-checks)
on Linux. No skipped tests are allowed. Check the [required tool
versions](docs/runtime.md) and replace the example path with the
dedicated analysis environment.

```bash
AI_BUDDY_SANDBOX_TEST=1 AI_BUDDY_TEST_RUNTIME="/example/envs/snp_buddies_env" \
  python -m tests.check_rollout
```

The [workstation rehearsal](docs/handoff.md#workstation-verification)
uses synthetic data and fake services. It needs no API key or reviewer
account. The human merge is simulated in a disposable repository.
For deployment, see the
[status of the 11 review findings](docs/handoff.md#status-of-review-findings),
[operator checklist](docs/handoff.md#10-check-the-handoff-before-rollout),
[approved plan](PLAN.md) and [data handling and review rules](AGENTS.md).
