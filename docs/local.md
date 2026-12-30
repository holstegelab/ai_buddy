# Local setup and checks

## Which environment do I need?

| Purpose | Requirements |
|---|---|
| Verify the catalog and prepare commands | [environment.yml](../environment.yml) in this project, plus a local Git checkout of SNPs_buddy |
| Ask local Llama to restate questions | A GGUF model, Linux bubblewrap (`bwrap`) with user namespaces and a trusted `llama-cpp-python` runtime. See the [CPU and GPU setup](#2-optional-local-llama). |
| Run the cohort TSV command yourself | Python 3.10+ in the assistant environment. The script uses the standard library for this output. |
| Operate the authorized writer | Separate optional [writer environment](../environment-writer.yml). See [hosted generation](handoff.md#hosted-generation) for setup and approval checks. |
| Run the low-depth workflow yourself | Snakemake 7, bcftools 1.17 and `awk`. The [workflow environment](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/envs/snp_buddies.yaml) is named `snp_buddies_env`. |
| Try a tested carrier-count branch yourself | Python 3.11 and `bcftools query` from the same `snp_buddies_env` environment. Follow the [instructions for the tested commit](publication.md). |

The upstream environment lists both `default` and `defaults` as channels.
Its conda solve is unverified. If setup fails, check those channels with
the maintainer before changing a shared environment.

## 1. Check the reviewed snapshot

Run `python -m ai_buddy catalog` from the assistant directory. The default
checkout is the sibling `../SNPs_buddy`. The [installed catalog](../ai_buddy/catalog.yaml)
records each script's interface, assumptions, environment, outputs and
side effects. The examples here use the [original pilot](../tests/fixtures/pilot.yaml)
with commands for `low_dp_counts.smk` and `cohort_af_pvalues.py` and
three scripts for manual inspection. On a newer pin, a reviewed match
returns a command and exit code 0 even if you request a change.

Try `python -m ai_buddy catalog --search "low_dp"` for a case-insensitive
literal search of the listed text. If a phrase is absent, try a synonym or
read the full list. A search miss alone cannot establish a need for new code.

The assistant reads Git objects directly to avoid uncommitted changes
or a provisional branch. The local `main` and, if present, the locally
recorded `origin/main` must match the pinned commit. A session can reuse
the tracked file list for that commit. Every lookup still verifies the
refs, commit, trees and all file contents, including the environment
and README. It never fetches remote updates. A successful check
establishes agreement with local records only.

If lookup fails, check `--repo` and the local Git history. For a changed
`main`, compare the new revision in an isolated checkout with the pin.
Recheck code, interfaces, assumptions, examples, environment and side
effects before updating the catalog and its tests. A changed denominator
or threshold also requires reviewing the matching logic. Leave the shared
checkout untouched.

After a [verified human merge](handoff.md#verify-a-human-merge),
maintainers can inspect a **trusted staged catalog** with `--catalog`.
Use an isolated checkout of the matching `main`. Replace the two
example paths below. The second command is for a merge adding the
carrier script.

```bash
repo='/example/merged/SNPs_buddy'
snapshot='/example/reviewed/catalog.yaml'
python -m ai_buddy catalog --repo "$repo" --catalog "$snapshot"
python -m ai_buddy ask --repo "$repo" --catalog "$snapshot" \
  --task carriers --ploidy diploid --missing-gt exclude --non-interactive
```

For a merged depth change, repeat the lookup with
`--task low-depth --threshold 10 --missing ignore --denominator observed --empty NA`.
Check the merged revision, listed command example and synthetic
expectation. For carriers, look for three carriers of allele 1 and
one of allele 2. For depth, check the 33.33% default and the 50.00%
observed result. The repeated question should return the matching
command. Omit `--catalog` for the bundled snapshot. Choosing a staged
file affects only that invocation.

## 2. Optional local Llama

Use `--session` to keep the model loaded for one user across follow-up
questions. Start in the `ai_buddy` directory on Spider with the reviewed
`../SNPs_buddy` checkout beside it. The [CPU environment](../environment-cpu.yml)
can launch either mode. Model files and the GPU runtime are separate.
Create the environment once. For GPU only, you can skip creation if
you already have `ai_buddy`.

```bash
conda env create -f environment-cpu.yml
```

Keep login-node checks small. Choose **one** allocation below for
Llama on a compute node. Skip `srun` if you already have a suitable
allocation. Check availability with `sinfo` and `scontrol show partitions`.
Both examples request 16 GB of host RAM for one node and two hours for
the whole session. The [Slurm CPU count](https://slurm.schedmd.com/srun.html)
sets the number of threads. If it is unset, match the fallback to your
allocated CPUs.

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

The worker uses a separate CUDA runtime. In the allocated shell, use
either `conda activate ai_buddy` or the launcher shown below.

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

At the question prompt, try “What percentage of samples have low depth
at each site?” Then ask “What if I divide by samples with reported depth
only?” The session keeps only the last confirmed scope as a hint.
Check the summary and confirm the biological choices each time. The
assistant prepares commands from reviewed templates. You run them.
Keep paths, sample identifiers and private data out of the question.

Add `--timings` to `python -m ai_buddy catalog` or `python -m ai_buddy ask`
to print elapsed seconds to standard error. Each lookup is timed, including
one per session question. A Llama reply adds a second timing. Time spent
typing is excluded. The first successful reply includes model loading.
To compare warm replies, keep the same model loaded and repeat the same
question, using `/new` before each repeat to clear the topic.

- At the question prompt, use `/new` to clear the topic and keep the
  model loaded. Use `/quit` to release it. At the shell prompt, record
  the job ID with `echo "$SLURM_JOB_ID"` before typing `exit` to release
  the interactive allocation started above.
- Omit `--session` for one question, command-line analysis choices,
  `--non-interactive` or [saving a request](#save-a-change-request).
  For the questionnaire alone, use `python -m ai_buddy ask`.

Size any whole-file analysis separately. The depth workflow uses one
core. It creates output under the directory where you run the displayed
setup. If you start in [job scratch](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html#using-local-scratch),
copy verified results to approved persistent storage before exiting.
A symlink to a shared VCF still reads the shared file.

To size your next session, set `job_id` to the recorded ID in the
original shell. Check elapsed time and peak RAM in the
[Slurm accounting](https://slurm.schedmd.com/sacct.html) step rows
where available.

```bash
sacct -j "${job_id:?Set job_id first}" --format=JobID,Partition,AllocCPUS,Elapsed,MaxRSS,State,ExitCode
```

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

Limit each question to 4,000 characters. The UTF-8 JSON record, including
any topic hint, must fit in 4,096 bytes and the prompt must fit the
model context. The worker has read-only access to the runtime and
weights, private temporary space, no network and no lab data mount.
If isolation fails, it stops. Review and documentation each use a fresh
[`agent_reply` worker](../ai_buddy/llama.py) without your session history.

## 3. Match the question

Run `python -m ai_buddy ask` to type a question at the prompt. The model
is optional. Even with Llama, only your explicit choices determine the
command. Check the scope and desired output before confirming them.
In a batch command, `--task` confirms both. The assistant checks common
conflicts between the question and your options. When it flags a conflict,
read the calculation and clarify the choice. A batch command returns 3
without preparing a command or saving a request.

| If you ask for | Check before continuing |
|---|---|
| Depth from `INFO/DP` | This is a site-level value. Both the low-depth count and cohort depth filter use per-sample `FORMAT/DP`. |
| Low DP at or below 10 reads | `--threshold 10` counts only depths below 10. For cohort AF, `--min-dp 30` includes calls at exactly 30 reads. |
| Low DP excluding missing values from the denominator | Use `--denominator observed`, then decide what to do if all depths are missing. |
| Carriers among cases only | The proposed script uses all sample columns. A cases-only count needs separate review. |
| Cohort AF for PASS records with minimum DP 50 | The pinned script ignores FILTER. Confirm the input was filtered as intended and set `--min-dp 50` for an inclusive cutoff. |

These wording checks cannot interpret every qualification. Review the
calculation even if no conflict is flagged.

### Spider workshop

For the [two workshop dialogues](../ai_buddy/SUGGESTIONS.md#ten-minute-demo-and-fallback)
at the original pin, expect exit code 0 for cohort AF with `--min-dp 0`,
4 for a whole-file carrier preview and 3 if you decline the proposed
scope. Leave out `--queue` and stop at the recommendation.

**The conflicting examples should now stop.** A cases-only carrier
request or a PASS-only cohort comparison asking for DP 50 with
`--min-dp 30` should return 3 with no command or saved request.
The earlier review records the behavior before this fix.

The workstation rehearsal used the original pin and invented paths.
The three dialogues returned 0, 4 and 3. The two conflicts above and a
low-depth question excluding missing values with `--denominator all`
each returned 3. A carrier request with no depth filter returned 4.
The test queue stayed empty throughout.

### Low depth

| Option | Meaning |
|---|---|
| `--task low-depth` | Confirm a count and percentage per VCF record across the whole file with no other filters or sample subsets. |
| `--threshold 10` | Count depths strictly below the supplied positive integer, measured in reads. |
| `--missing ignore` | Exclude missing depths from the low count. Use `low` to count them as low. |
| `--denominator all` | Divide by all samples. Use `observed` to count only samples with reported depth. |
| `--empty NA` | With `observed`, keep records with no reported depth and mark the percentage undefined. Other choices are `skip` (omit the row) and `zero` (report 0%). |
| `--non-interactive` | Show unresolved choices and stop instead of prompting. |
| `--vcf '/example/demo.vcf'` | Optional. If supplied, use a printable absolute path ending in `.vcf` or `.vcf.gz`, including for a change request. Keep paths out of the model question. |

For example, try a different denominator.

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator observed --non-interactive
```

Expect 50.00% for `8, 10, .` and exit code 3. With no reported depths,
the denominator would be zero, so the assistant asks for `--empty`.
Adding `--empty NA` resolves that question and produces exit code 4.
Combining `low` with `observed` is invalid
because the numerator would count samples excluded from the denominator.
For the reviewed `all` definition, omit `--empty`. All-missing depths
already give 0.00%.

### Save a change request

Two requests can be queued locally. The first would change
`low_dp_counts.smk` to support the whole-file `FORMAT/DP < 10`
calculation with `ignore`, `observed` and `NA`. The second would add
a [carrier counts script](#carrier-counts). Other differences need
separate inspection. An exact match always gives the command. A missing
answer, failed lookup or ambiguous question cannot justify requesting
code.

Add `--request-change` for a preview. To save it, add `--queue` with a
private directory on approved persistent storage. Use the example
below if your home directory is persistent. Otherwise change
`queue_dir` first. Keep it outside the checkout and Spider's temporary
`$TMPDIR`.

```bash
queue_dir="$HOME/.ai_buddy-pending"
mkdir -p -m 0700 -- "$queue_dir"
```

Once the directory is ready, run only the command for your request.
For [carriers](#carrier-counts), skip the depth example below.

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator observed --empty NA \
  --request-change --queue "${queue_dir:?Set queue_dir first}" --non-interactive
```

Expect exit code 4 and `Queued locally`. **Dispatcher intake is
unconfirmed.** The [queue](../ai_buddy/queue.py) stores one `<key>.json`
per specification. It contains the reviewed revision and agreed
calculation, excluding private paths, questions and model suggestions.
Keep the directory private (`0700`) and the file owner-only (`0600`).
Identical requests reuse the same valid file.

If the dispatcher cannot read your private directory, transfer only
the unchanged `<key>.json` and full key through the lab's approved
private channel. Keep the directory permissions intact. Before leaving
Spider, confirm the [dispatcher](handoff.md#open-a-pending-request-locally)
has validated the request and retained its own copy. Without confirmation,
keep the file and treat the request as saved only on your machine.
Saving contacts no service and grants no spending approval.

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

To save this request, first set up the [persistent private
queue](#save-a-change-request). In the same shell, run

```bash
python -m ai_buddy ask --task carriers --ploidy diploid \
  --missing-gt exclude --request-change --queue "${queue_dir:?Set queue_dir first}" \
  --non-interactive
```

At the pinned revision, expect exit code 4 and a saved specification.
Omit `--queue` and its argument to preview it. The optional `--vcf` path
must be absolute and end in `.vcf`. Compressed inputs are unsupported.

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
[independent checks](handoff.md#9-check-a-new-carrier-count-script)
for the proposed command and edge cases.

### Exit codes

These codes describe individual commands. In a session, read each
response at the prompt. A normal `/quit` returns 0.

| Exit code | Meaning |
|---|---|
| 0 | Catalog listed or searched, or an exact match was displayed. |
| 2 | Invalid input, lookup or model failure, or interrupted clarification. Check the message. |
| 3 | More information or manual review of candidates is needed. |
| 4 | No exact match. Read the message to distinguish a mismatch, a local preview or a saved request. |

### Check the displayed low-depth commands

1. Prepare commands on the machine where you intend to run them, so the
   checkout and input paths are correct. Supply `--vcf` with a quoted path
   to let the assistant handle spaces and shell metacharacters. Keep the
   printed commands private.
2. In one Bash shell, start from a writable directory. The printed setup
   creates a fresh directory, exports the workflow and environment from
   the exact Git revision, and links the VCF under a safe local name.
   The workflow uses the name before the first dot. Keep runs separate
   because `demo.vcf` and `demo.filtered.vcf` both produce
   `demo.low_dp_counts.tsv`. The workflow inserts paths unquoted, so a
   stem with unsafe characters becomes `input`.
   Without `--vcf`, paste the absolute path as plain text at the Bash
   prompt. The link is then named `demo.vcf`.
3. Use the printed environment setup and run the targeted Snakemake
   **dry run**. Inspect the input, rule and expected output. Stop on any
   error. The subsequent full run scans the entire VCF, which may take
   considerable time on large files. Avoid region mode. It forces
   compression and indexing beside the input and reuses a temporary filename.
4. Compare the first rows with the printed `bcftools query` check. Count
   reported depths below 10. A missing genotype with `FORMAT/DP` of 0
   still counts as low. For the default `all` mode, divide by the
   number of sample columns. For a verified `observed` revision, divide
   by the number of reported depths and expect `NA` when none are
   reported. Multiply a defined fraction by 100 and check two decimals.

For synthetic sample depths `8, 10, .`, expect this row in
`demo.low_dp_counts.tsv` with the default `all` denominator.

```text
chr1	101	1	33.33%
```

The headerless columns give the contig, 1-based position, low-depth
sample count and percentage. Each VCF record has its own row, even
when two records share a position.

## Offline checks

From the assistant directory with `ai_buddy` active, run

```bash
python -m unittest tests.test_catalog tests.test_cohort tests.test_cli \
  tests.test_llama tests.test_llama_session
```

These checks can skip cases when the sibling checkout is missing. For
release, use the [full rehearsal with no skips](handoff.md#run-offline-checks).
The [historical pilot](../tests/fixtures/pilot.yaml) keeps the original
examples reproducible as the installed catalog changes. Where available,
the cohort checks use that exact Git revision, verify the script digest
and try invented inputs in a temporary directory. They distinguish the
two known statistical errors from the valid two-ALT example, which gave
AF 0.25 and 0.75 and one unusable call in three. Llama tests use simulated
replies.

An earlier check of the displayed depth commands used Snakemake 7.32.4
and bcftools 1.19 on a synthetic VCF. The `8, 10, .` row gave 33.33%, and
an all-missing record gave 0.00%. Publication requires a separate
[isolated check with bcftools 1.17](runtime.md). See the
[full offline checks](handoff.md#run-offline-checks) for the dispatcher,
carrier and depth tests, publication rehearsal and simulated human review.

### Optional Linux worker check

A Linux-64 conda dry run of `environment-cpu.yml` selected
`llama-cpp-python` 0.3.38 and `llama.cpp` 13209 (CPU MKL build)
without CUDA. This checked dependency resolution only.

From the project root, run the [worker check](../tests/check_llama_worker.py)
with bubblewrap and user namespaces enabled. Use the system Python 3.10+
with its standard library under `/usr/lib`. Other layouts skip the test.

```bash
/usr/bin/python3 -Bs -W error -m unittest -v tests.check_llama_worker
```

This check passed on the workstation. The real bubblewrap worker used
a temporary Python runtime, a stub `llama_cpp` module and fake weights.
Each simulated mode handled three questions with one model load.
The test simulated GPU device mounts and layer counts. Review and
documentation ran in separate sessions with 17,000-character prompts.
The worker rejected a truncated reply and had no access to the test
environment variable or private file. Real GGUF inference, GPU offload
and Spider execution remain unverified.
