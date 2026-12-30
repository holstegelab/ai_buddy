# ai_buddy

**Turn a question about a VCF into a command you can check and run.**
ai_buddy helps you choose a reviewed [SNPs_buddy](https://github.com/holstegelab/SNPs_buddy)
script, clarify the biological assumptions and check the expected output
against a small example.

The command-line assistant works locally. It shows the script revision,
environment and commands. **You run the analysis.** The assistant never
opens your VCF or submits a job.

[Quick start](#quick-start) · [Supported questions](#supported-questions) · [CPU and GPU sessions](#optional-local-llama) · [Local guide](docs/local.md)

## Quick start

Try the built-in questionnaire without a dataset, model weights, a GPU
or an API key. Start in the root of this repository, beside
[environment.yml](environment.yml). Create the conda environment once.

```bash
conda env create -f environment.yml
conda activate ai_buddy
```

The catalog reads Git objects from `../SNPs_buddy`. If you need a copy,
clone the scripts into that sibling directory.

```bash
git clone --branch main https://github.com/holstegelab/SNPs_buddy.git ../SNPs_buddy
```

If you already have the scripts elsewhere, add `--repo "/path/to/SNPs_buddy"`
to each `catalog` or `ask` command. Use a Git checkout with its history.

```bash
python -m ai_buddy catalog --search low_dp
python -m ai_buddy ask "What percentage of samples have low depth at each site?"
```

Answer `yes`, `10`, `ignore` and `all` at the prompts. You can repeat the
same question without prompts.

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator all --non-interactive
```

> [!NOTE]
> If local `main` or the locally recorded `origin/main` differs from the
> [reviewed revision](ai_buddy/catalog.yaml), the assistant tells you.
> Unchanged scripts stay available at the reviewed revision and changed
> scripts stop. Even a new clone can be ahead. See
> [the reviewed catalog](docs/local.md#the-reviewed-catalog).

## Why the denominator matters

Suppose one VCF record has sample depths (`FORMAT/DP`) of `8`, `10` and
`.` (missing). Only 8 is **strictly below 10 reads**. The denominator
changes the predicted percentage.

| Samples included | Calculation | Expected result | Bundled pilot |
| --- | ---: | ---: | --- |
| All samples | 1 / 3 | **33.33%** | Reviewed command |
| Samples with reported depth | 1 / 2 | **50.00%** | Change preview |

The first example prints a separate Snakemake dry run and a full command
for [low_dp_counts.smk](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/low_dp_counts.smk).
Inspect the dry run before scanning a whole VCF. See the
[expected TSV and checks](docs/local.md#low-depth).

To preview the second calculation, choose what happens when every depth
is missing. Here `NA` keeps the record and marks the percentage undefined.

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator observed --empty NA \
  --request-change --non-interactive
```

An [exit code](docs/local.md#exit-codes) of **4** is expected for this
preview. Exit code **3** means the assistant needs clarification.

If your chosen options do not cover part of your question, such as "fewer
than 20 reads" when you chose 10, the assistant names it. At a prompt it
asks whether to continue. With `--non-interactive` it stops with exit code 3.
These checks can miss an unusual phrasing, so compare the printed
calculation with what you meant.

## Supported questions

| Question | What the bundled catalog offers |
| --- | --- |
| [How many samples have low depth?](docs/local.md#low-depth) | A count and percentage per VCF record across all samples. |
| [How do allele frequencies differ between cohorts?](docs/local.md#cohort-allele-frequencies) | A command for a filtered VCF and sample lists. The table includes allele frequencies, missingness and pairwise comparisons. |
| [How many samples carry each alternate allele?](docs/local.md#carrier-counts) | A local preview for a new script. A diploid `1/1` genotype contributes two allele copies but one carrier. |

Run `python -m ai_buddy catalog` to see all five scripts, including three
that require manual inspection.

> [!WARNING]
> The reviewed cohort script ignores the VCF `FILTER` column. It can
> miscount invalid allele indices and overstate very small Fisher p-values.
> [Check these cases independently](docs/local.md#cohort-allele-frequencies).

## Optional local Llama

Llama can restate your question and flag missing details. You confirm
the choices that determine the command. Follow the [CPU setup](docs/local.md#cpu-session)
or [GPU setup](docs/local.md#gpu-session) for Linux, bubblewrap, a compatible
runtime and local GGUF weights. Weights are separate from this repository.

After setup, choose one session. On Spider, one compute allocation covers
follow-up questions until it ends.

```bash
# CPU, Llama 3.2 3B
python -m ai_buddy ask --llama cpu --session --timings --threads 8 --timeout 300

# GPU, Llama 3.1 8B
python -m ai_buddy ask --llama gpu --session --timings --threads 4 --gpu-layers -1 --timeout 300
```

Match `--threads` to your allocated CPUs. The first question loads the
model. Use `/new` to clear the topic while keeping the model loaded and
`/quit` to close it. See [model and runtime overrides](docs/local.md#change-the-model-or-runtime).

## Privacy and review

Keep identifiers and private paths out of questions and GitHub issues.
Use invented examples when reporting a problem. The `ask` command makes
no paid calls. `--request-change` previews a specification and
[`--queue`](docs/local.md#save-a-change-request) saves it privately.
Saving a request does not send it to a service.

A separate [operator workflow](docs/handoff.md) can send an approved,
sanitized coding request to Claude. Proposed scripts undergo isolated
checks and [human review](docs/publication.md) before merging.

## Offline tests

```bash
python -m unittest discover -s tests -t .
```

The default suite uses synthetic inputs and simulated services. It skips
isolated checks and can skip more when the sibling checkout is missing.
Before deployment, use the [full rehearsal](docs/handoff.md#run-offline-checks)
with the [required tools](docs/local.md#environments). Real Llama inference
and GPU offload on Spider still [need verification](PLAN.md#before-live-use).
