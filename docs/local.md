# Using the assistant

## Environments

| Purpose | What you need |
|---|---|
| Prepare commands | [environment.yml](../environment.yml) (Python 3.10+, PyYAML 6+, Git 2.30+) and a local SNPs_buddy checkout |
| Use local Llama | [environment-cpu.yml](../environment-cpu.yml), a GGUF model and Linux bubblewrap with user namespaces |
| Run the cohort command | Python 3.10+. The assistant environment is enough. |
| Run the low-depth workflow | Snakemake 7, bcftools 1.17 and `awk` from the [SNPs_buddy environment](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/envs/snp_buddies.yaml), `snp_buddies_env` |
| Operate the Claude writer | [environment-writer.yml](../environment-writer.yml). See [hosted generation](handoff.md#hosted-generation). |

A solver dry run on 30 December 2026 could resolve `snp_buddies_env` for Linux,
but nobody has installed and tested it as a whole. If setup fails, check its two
similar channels, `default` and `defaults`, with the maintainer.

## The reviewed catalog

`python -m ai_buddy catalog` lists each script with its assumptions,
outputs and side effects. Add `--search "low_dp"` for a literal text search.
A search miss alone does not mean that new code is needed.

The [catalog](../ai_buddy/catalog.yaml) is tied to one SNPs_buddy commit.
Every lookup checks that commit and its files in your local Git history.
Uncommitted edits never affect a recommendation, and nothing is fetched
from GitHub.

If your local `main` or `origin/main` differs from the reviewed commit, the
assistant tells you so. Scripts whose code and support files are the same stay
available, and the command still uses the reviewed commit. A changed script
stops with exit code 2, new scripts are listed as not reviewed, and change
requests wait. A maintainer then compares the new code, assumptions and
examples in a separate checkout before updating the catalog and its tests.

To inspect a [staged catalog](handoff.md#verify-a-human-merge) after a merge,
add `--catalog '/example/reviewed/catalog.yaml'` and point `--repo` to a
checkout of the matching `main`.

## Match the question

Only your explicit choices determine the command, also when Llama is on.
With `--task`, you confirm the whole calculation below.

The assistant stops when your words contradict your options. It also names
words and numbers that the calculation does not apply. At a prompt you can
answer `yes` to continue without them. With `--non-interactive` it returns 3
and prepares nothing. An ordinary word can be flagged too, in which case
rephrase or leave the question out and use only the options.

| If you ask for | Check |
|---|---|
| Depth from `INFO/DP` | That is a site value. Both calculations use per-sample `FORMAT/DP`. |
| Depth at or below 10 | `--threshold 10` counts only depths below 10. The cohort option `--min-dp 30` includes 30. |
| Cases only, a region or PASS records | No calculation selects these. Filter your input first. |

### Low depth

| Option | Meaning |
|---|---|
| `--task low-depth` | Count and percentage per VCF record, across the whole file, with no other filters or sample subsets |
| `--threshold 10` | Count depths strictly below this number of reads |
| `--missing ignore` | Leave missing depths out of the low count. `low` counts them as low. |
| `--denominator all` | Divide by all samples. `observed` divides by samples with a reported depth. |
| `--empty NA` | With `observed`, what to report if every depth is missing. `skip` omits the row, `zero` reports 0%. |
| `--vcf '/example/demo.vcf'` | Optional absolute path ending in `.vcf` or `.vcf.gz` |

The [reviewed workflow](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/low_dp_counts.smk)
divides by all samples and reports 0.00% when every depth is missing. It
ignores genotype and quality flags, so a missing genotype with depth 0 counts
as low. Two records at one position give two rows. For the invented depths
`8, 10, .` at `chr1` position 101, expect this row in
`demo.low_dp_counts.tsv`. The columns have no header and give the contig,
1-based position, low count and percentage.

```text
chr1	101	1	33.33%
```

To run the displayed commands:

1. Start in a writable directory on the machine that has your VCF. The setup
   creates a fresh directory, exports the workflow from the reviewed commit
   and links your VCF under a safe name. A stem with unsafe characters
   becomes `input`. If you left out `--vcf`, paste the path without quotes
   when asked. The link is then named `demo.vcf`.
   The workflow uses the name before the first dot. Keep runs separate
   because `demo.vcf` and `demo.filtered.vcf` both produce
   `demo.low_dp_counts.tsv`.
2. Run the Snakemake **dry run** and check the input, rule and output. Stop
   on any error. The full run scans the whole VCF.
3. Compare the first rows with the printed `bcftools query` check.

Avoid region mode on original files. It forces compression and indexing
beside the input and reuses a fixed temporary file name.

### Cohort allele frequencies

```bash
python -m ai_buddy ask --task cohort-af --vcf '/example/demo.vcf' \
  --cohort 'Cases=/example/a.tsv' --cohort 'Controls=/example/b.tsv' \
  --sample-column 2 --header yes --min-dp 30 --non-interactive
```

Replace the example paths before using the displayed command. The
assistant checks path syntax without opening the VCF or manifests.
If you installed only the Llama launcher, use `conda activate ai_buddy_cpu`
for the printed `conda activate ai_buddy` step.
Start in a writable directory. The printed setup exports the reviewed
script into a new directory to avoid overwriting `cohort_af.tsv`.

- Give one `--cohort NAME=/absolute/path.tsv` per group. Use distinct
  labels starting with a letter or digit. Letters, digits, dot, dash
  and underscore are allowed. Avoid `_vs_` and a trailing `_vs` because
  the script combines labels in pairwise column names.
- Use tab-separated manifests with the same 1-based ID column and header
  setting (`yes` or `no`). Manifest IDs must match VCF sample names
  after removing surrounding whitespace. Duplicate
  entries in one manifest and IDs absent from the VCF are ignored.
  At least one ID per group must match. Check for overlap between groups
  and keep warnings private because they can include sample IDs.
- Start with a filtered VCF. The script ignores the FILTER column.
  A genotype must be fully called. With `--min-dp 30`, each record needs
  FORMAT/DP and a sample needs at least 30 reads. A missing or lower DP
  makes the call unusable. Set `--min-dp 0` to ignore DP.
- Expect one row per single-character REF and ALT pair, including
  single-character non-base symbols. The table gives contig, 1-based
  position, a constructed `snp_id` (`chrom_pos_ref_alt`), REF and ALT.
  Each group gets AF as a fraction
  and missingness as a percentage. Each pair gets an allele odds ratio
  and a two-sided Fisher p-value. Undefined values use `NA`.
- At a two-ALT site with passing calls `1/2` and `2|2` plus one partial
  call `0/.`, expect first-ALT AF 1/4 and second-ALT AF 3/4. Both rows
  have 33.33% missingness. Other alleles stay in the denominator.

**Two limitations need manual review at the pinned revision.**

- Check allele indices against each record's ALT list. At a one-ALT
  site, `0/2` is invalid. The script can count it as two called alleles
  and no ALT copies. If it is the only call, AF and missingness both
  appear to be zero. Do not interpret affected rows.
- Recalculate very small two-sided Fisher p-values independently. For
  ALT and other allele counts of `40, 0` versus `0, 40`, only the two
  extreme tables qualify. The exact value is about `1.86e-23`. The
  pinned script's tolerance lets other tables contribute and gives
  about `1.83e-15`.

The script scans the whole VCF. Even for TSV-only output, it stores
plot points for up to `n × (n − 1) / 2` pairs per row. Ten cohorts and
a million rows can mean 45 million points. Check for a successful exit
before using the TSV. A late failure can leave a partial table.
Plotting and custom missing-value labels require manual inspection.

### Carrier counts

The original pilot has no command for counting distinct carriers of
each alternate allele. The cohort tool counts ALT copies to estimate
allele frequencies. A sample with `1/1` contributes two copies to that
calculation and one carrier to the requested count.

```bash
python -m ai_buddy ask --task carriers --ploidy diploid \
  --missing-gt exclude --request-change --non-interactive
```

At the pinned revision this previews a request for a new script and returns
exit code 4. The optional `--vcf` path must be absolute and end in `.vcf`.

The agreed input is a plain, uncompressed multi-sample VCF with a
`FORMAT/GT` declaration in the header. For each record, count each sample
at most once per ALT. Each sample column counts separately. To interpret
the result as a count of people, supply one sample per person. Phasing
does not affect the count. Exclude missing and partially missing
genotypes, including `1/.`. Complete calls must be
diploid and use allele indices from 0 through the number of ALTs at that
record. Reject a call outside those limits. No depth, quality or FILTER
selection is applied. Skip records without an ALT.

For one invented record at `chr1`, position 101 with REF `A`, ALT
`C,G` and genotypes `0/1`, `1/1`, `1/2` and `./.`, expect

```text
CHROM	POS	REF	ALT	carriers
chr1	101	A	C	3
chr1	101	A	G	1
```

The tab-separated output keeps record and ALT order. POS is 1-based.
The last column counts samples. If bcftools reports all genotypes missing
for a record, each ALT gets zero carriers. A VCF with only a header gives
a header-only table. This is a predicted example. Use a fresh output path
and allow for a full VCF scan when running a [tested branch](publication.md).
See the
[independent checks](handoff.md#expected-carrier-results)
for the proposed command and edge cases.

## Save a change request

Two requests can be saved. One adds `--denominator observed --empty NA` to the
low-depth workflow at 10 reads with missing values ignored. The other adds the
[carrier script](#carrier-counts). Anything else needs a separate discussion.

`--request-change` shows a preview. Add `--queue` to save it in a private
directory that persists. On Spider, avoid `$TMPDIR`, which is deleted with
the allocation.

```bash
queue_dir="$HOME/.ai_buddy-pending"
mkdir -p -m 0700 -- "$queue_dir"
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator observed --empty NA \
  --request-change --queue "$queue_dir" --non-interactive
```

Expect exit code 4 and `Queued locally`. The saved `<key>.json` holds the
reviewed commit and the agreed calculation, without paths or your question.
It contacts nobody and spends nothing.

**The dispatcher does not have your request yet.** Send the operator the
unchanged file and its full key through the lab's approved private channel,
and keep your copy until they confirm [intake](handoff.md#open-a-pending-request).
The key alone cannot retrieve the file.

## Optional local Llama

`--session` keeps the model loaded across follow-up questions. The
[CPU environment](../environment-cpu.yml) can launch either mode. Create it
once. Model files and the GPU runtime are separate.

```bash
conda env create -f environment-cpu.yml
```

Run Llama on a compute node. The examples ask for two hours and 16 GB of host
RAM. Check availability with `sinfo`.

### CPU session

Request a [Spider CPU allocation](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html).

```bash
srun --partition=normal --nodes=1 --ntasks=1 --cpus-per-task=8 --mem=16G \
  --time=02:00:00 --pty bash -il
```

In the allocated shell, run

```bash
conda activate ai_buddy_cpu
python -m ai_buddy ask --llama cpu --session --timings \
  --threads "${SLURM_CPUS_PER_TASK:-8}" --timeout 300
```

### GPU session

For the larger model, request a [Spider GPU allocation](https://doc.spider.surfsara.nl/en/latest/Pages/gpu_on_spider.html).

```bash
srun --partition=gpu_a100_22c --gpus=a100:1 --nodes=1 --ntasks=1 \
  --cpus-per-task=4 --mem=16G --time=02:00:00 --pty bash -il
```

In the allocated shell, run

```bash
conda activate ai_buddy_cpu
python -m ai_buddy ask --llama gpu --session --timings \
  --threads "${SLURM_CPUS_PER_TASK:-4}" --timeout 300 --gpu-layers -1
```

After the first question, look for `GPU offload verified` and the layer
count. With `-1` the two counts should match. If verification fails,
check the allocation and CUDA runtime. The worker stops on failure.
If you choose a `gpu_a100_mig` slice instead, first check access and
model fit in 20 GB of device memory. Reduce both the CPU request and
thread count to at most three per slice.

### Follow-up questions

Try “What percentage of samples have low depth at each site?” and then “What if
I divide by samples with reported depth only?” The session keeps only the last
confirmed topic as a hint. You confirm the biological choices each time. Keep
paths and sample identifiers out of the question.

- `/new` clears the topic and `/quit` releases the model. Then type `exit` to
  release the allocation.
- If Llama gives an unusable reply, the session continues with the
  questionnaire. If the worker stops or times out, the session ends.
- `--timings` prints lookup and reply times. The first reply includes loading.
- Leave out `--session` to pass analysis choices as options or to
  [save a request](#save-a-change-request).

Size the analysis job separately. The depth workflow uses one core.

### Change the model or runtime

| Mode | Default runtime | Default file in `../llama/models/` |
|---|---|---|
| `--llama cpu` | Active Python prefix (`sys.prefix`) | `Llama-3.2-3B-Instruct-Q4_K_M.gguf` |
| `--llama gpu` | `../llama/conda-env` | `Meta-Llama-3.1-8B-Instruct-Q5_K_M.gguf` |

With either preset, add `--model "/path/to/chat.gguf"` to change the
weights or `--runtime "/path/to/llama-env"` to select a trusted conda
prefix. Without a preset, supply both together. The interpreter must
resolve inside `bin/` and `lib/` must be a real directory.

- `--threads` accepts 1–128 CPU threads, default 4. Stay within the allocation.
- `--timeout` accepts a positive number of seconds up to 3,600 per reply,
  default 120. The examples allow 300 seconds for the initial model load.
- `--llama gpu` defaults to `--gpu-layers -1` for all layers. Request 1–1,024
  for partial offload, for example `--gpu-layers 12`. The worker checks
  the requested count up to the number of available layers. CPU mode uses 0.

Questions can have up to 4,000 characters. The question and topic hint together must fit in
4,096 bytes as one JSON record. The worker reads only the runtime
and weights. It has no network and no access to lab data. If isolation fails,
it stops.

## Exit codes

These codes describe individual commands. In a session, read each
response at the prompt. A normal `/quit` returns 0.

| Exit code | Meaning |
|---|---|
| 0 | Catalog listed or searched, or an exact match was displayed. |
| 2 | Invalid input, lookup or model failure, or interrupted clarification. Check the message. |
| 3 | More information is needed, or part of the question is not covered. |
| 4 | No exact match. Read the message to distinguish a mismatch, a local preview or a saved request. |

## Optional Linux worker check

From the project root, check the isolated Llama worker with a stub model.
It needs bubblewrap and a system Python 3.10+ under `/usr/lib`.

```bash
/usr/bin/python3 -Bs -W error -m unittest -v tests.check_llama_worker
```

This passed on the workstation. Real GGUF inference, GPU offload and Spider
still need a check. See [the full offline checks](handoff.md#run-offline-checks)
for everything else.
