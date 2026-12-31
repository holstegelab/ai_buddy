# Setting up models

For whoever prepares the local model, checks an installation or changes how ai_buddy works.
To ask questions, read [Using ai_buddy](using.md).

[Environments](#environments) · [Local model](#optional-local-llama) · [How new scripts are made](#how-new-scripts-are-made) ·
[Exit codes](#exit-codes) · [Tests](#offline-tests)

## Environments

Create one environment. It covers the assistant, local Llama on a CPU and the
Claude client. Git and Python come with it.

```bash
conda env create -f environment.yml
conda activate ai_buddy
```

Two things stay separate.

| Separate | Why |
|---|---|
| `snp_buddies_env`, to run the SNPs_buddy commands yourself | [SNPs_buddy](https://github.com/holstegelab/SNPs_buddy/blob/main/envs/snp_buddies.yaml) pins bcftools 1.17 and Snakemake 7. Conda cannot install those together with Llama. You only need it to run an analysis. |
| `../llama/conda-env`, for Llama on a GPU | It holds the CUDA build. `--llama gpu` finds it, so you never activate it. |

Both environments were created on a Linux test machine on 30 December 2026, but not yet on Spider. If `snp_buddies_env`
fails there, check its two similar channels, `default` and `defaults`, with the maintainer.

`environment.yml` also installs the short command `ai_buddy` with `pip install -e .`, which keeps using this folder. In an environment
from before 30 December 2026, run `pip install --no-deps -e .` once. This needs write access to the folder, because it adds
`ai_buddy.egg-info` there. Do not commit that folder. The longer `python -m ai_buddy` and
`python -m ai_buddy ask` keep working without it.

## Shared Claude budget

Leave Claude disabled until the administrator has verified the workspace spending limit and the storage used for both ledgers.
Local recommendations and the local writer need no billing setup.

The administrator sets `AI_BUDDY_LAB_LEDGER` to the same absolute SQLite file for all users in the approved environment.
Use a dedicated directory accessible only to trusted billing participants. Every writer needs permission to update the file
and create SQLite journals beside it. Anyone with write access could change the balance. Keep the provider's limit in place.
Use persistent storage with tested SQLite locking and rollback journals. If these cannot be guaranteed across nodes,
keep using `--writer local`. Never use a separate copy of the lab ledger for each user or node.

At the start of each UTC month the administrator verifies the amount available for ai_buddy. Deduct prior charges and
outstanding reservations outside this ledger from the lower of $100 and the workspace limit. Account for older private
ledgers during migration. With the verified amount in `AVAILABLE_USD`, run this once from the ai_buddy environment.

```bash
python - <<'PYTHON'
from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
from ai_buddy.budget import open_lab_month

path = Path(os.environ["AI_BUDDY_LAB_LEDGER"])
month = datetime.now(timezone.utc).strftime("%Y-%m")
open_lab_month(path, month, available=Decimal(os.environ["AVAILABLE_USD"]))
PYTHON
```

A second initialization of the same month fails to prevent an accidental reset. Unknown charges retain their holds.
Use `ai_buddy costs` with the same shared ledger to reconcile a confirmed bill. The shared file contains only month,
balance, random reservation tokens and amounts. Request details remain in each user's private ledger.

## Optional local Llama

Without a question, `--llama` keeps the model loaded for one question after another. With a question between quotes it
answers once, unless you add `--session`. The `ai_buddy`
environment starts either mode and includes the bubblewrap sandbox. You also need
a GGUF model and a Linux system that allows user namespaces.

Run Llama on a compute node. The examples ask for two hours. Check availability
with `sinfo`. Both examples use `--writer off` to keep questions local and
use only existing scripts. To generate a new script, see
[who writes](using.md#who-writes) and [what Claude receives](using.md#what-claude-receives).

## CPU session

Request a [Spider CPU allocation](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html).

```bash
srun --partition=normal --nodes=1 --ntasks=1 --cpus-per-task=8 --mem=16G \
  --time=02:00:00 --pty bash -il
```

In the allocated shell, run

```bash
conda activate ai_buddy
ai_buddy --llama cpu --writer off
```

## GPU session

For the larger model, request a [Spider GPU allocation](https://doc.spider.surfsara.nl/en/latest/Pages/gpu_on_spider.html).

```bash
srun --partition=gpu_a100_22c --gpus=a100:1 --nodes=1 --ntasks=1 \
  --cpus-per-task=8 --mem=48G --time=02:00:00 --pty bash -il
```

In the allocated shell, run

```bash
conda activate ai_buddy
ai_buddy --llama gpu --writer off
```

Llama loads for the first question that names no supported calculation. Look then for `GPU offload verified` and the layer
count. With `-1` the two counts should match. If verification fails,
check the allocation and CUDA runtime. The worker stops on failure.
A `gpu_a100_mig` slice has 20 GB, too little for the default model. Use the
8B model there, with at most three CPUs and threads per slice.

## The larger GPU model

The GPU preset looks for `Qwen3.8-27B-Q6_K.gguf` in `../llama/models/`.
Check access, storage and available device memory first. If you choose
this model, run the download from the root of your ai_buddy checkout.

```bash
conda activate ai_buddy
pip install -U "huggingface_hub[cli]"
hf download bartowski/Qwen3.8-27B-GGUF --include "Qwen3.8-27B-Q6_K.gguf" \
  --local-dir ../llama/models
```

If that file is absent and the 8B Llama file is present, `--llama gpu`
uses the smaller model and tells you. You can also specify a different
[model and runtime](#change-the-model-or-runtime).

| Model | Memory | Where |
|---|---|---|
| [Qwen3.8-27B Q6_K](https://huggingface.co/bartowski/Qwen3.8-27B-GGUF) | 24 GB | One A100. The default. |
| [Llama 3.3 70B Q4_K_M](https://huggingface.co/bartowski/Llama-3.3-70B-Instruct-GGUF/tree/main) | 42.5 GB | Needs both GPUs of a node, `--gpus=a100:2`. Select it with `--model`. |

The CUDA runtime in `../llama/conda-env` must know the `qwen35` architecture. If the model does
not load, update llama-cpp-python there (0.3.38 knows it) or use `--model` with the 8B file.

## Follow-up questions

Ask one question after another. Llama answers only when your words match no
supported calculation, because the built-in questions cover the rest. The session keeps only the last
confirmed topic as a hint. You confirm the biological choices each time. Keep
paths and sample identifiers out of the question.

- `/new` clears the topic and `/quit` releases the model. Then type `exit` to
  release the allocation.
- If Llama gives an unusable reply, the session continues with the
  built-in questions. If the worker stops or times out, the session ends.
- Add `--timings` to print lookup and reply times. A question without Llama has no
  reply time. The first reply includes loading.
- To use options such as `--vcf` or `--task`, give a question or a task on the command line. ai_buddy then answers once.

The analysis gets [its own job](using.md#the-spider-job).

## Change the model or runtime

| Mode | Default runtime | Default file in `../llama/models/` |
|---|---|---|
| `--llama cpu` | Active Python prefix (`sys.prefix`) | `Llama-3.2-3B-Instruct-Q4_K_M.gguf` |
| `--llama gpu` | `../llama/conda-env` | `Qwen3.8-27B-Q6_K.gguf`, or `Meta-Llama-3.1-8B-Instruct-Q5_K_M.gguf` until that is there |

With either preset, add `--model "/path/to/chat.gguf"` to change the
weights or `--runtime "/path/to/llama-env"` to select a trusted conda
prefix. Without a preset, supply both together. The interpreter must
resolve inside `bin/` and `lib/` must be a real directory.

- `--threads` accepts 1–128 CPU threads. The default is the number of cores of your Slurm job, or 4 outside a job.
- Every reply may take 1,200 seconds, including the initial model load. Use `--timeout`
  with up to 3,600 seconds to allow more. A lower number has no effect.
- `--llama gpu` defaults to `--gpu-layers -1` for all layers. Request 1–1,024
  for partial offload, for example `--gpu-layers 12`. The worker checks
  the requested count up to the number of available layers. CPU mode uses 0.

Questions can have up to 4,000 characters. The worker reads only the runtime
and weights. It has no network and no access to lab data. If isolation fails,
it stops.

## How new scripts are made

[New scripts](using.md#new-scripts) says what users see. This section is about the agents behind it.

### Skills

Skills are short texts on how to do one job well. They are the same for the local model and Claude
and lie in `ai_buddy/skills/`, with their source and licence. Edit a file to change how an agent works.

| Agent | From [Matt Pocock's skills](https://github.com/mattpocock/skills) | From [pstack](https://github.com/PickleBoxer/pstack) | FAIR |
|---|---|---|---|
| Asks | `grilling`, `domain-modeling` | | |
| Designs | `domain-modeling` | `subtract-before-you-add` | yes |
| Checks the biology of the design | `tdd` | | yes |
| Writes | | `boundary-discipline`, `laziness-protocol`, `fix-root-causes` | yes |
| Checks the biology of the script | | `explain-the-number` | yes |
| Checks the code | `code-review` | `prove-it-works` | yes |

### FAIR checks

| Checked by the program, a failure stops the work | Judged by the agents | Left to you |
|---|---|---|
| Unique identifier, summary and keywords | Search terms and standard names | A DOI or an entry in a catalogue |
| Column names and types match the table, every column has a unit, `NA` for missing | Whether units and meanings are correct | Who may use the table, and a contact |
| Genome build and 0-based or 1-based are stated for position columns | Whether they are correct | A licence |
| Help text for every option | No threshold hidden in the code | |
| Checksums, versions, settings and run times are saved. A script that was changed does not run. If an input changes during the run, no metadata is written. | Same row order every time | |

Files above 20 GB get a size but no checksum. The program recognizes position columns by a
name such as `pos` or `start` in a table that also has `chrom`. These rules cover new scripts, not the existing SNPs_buddy workflows.

## Exit codes

These codes describe individual commands. In a session, read each
response at the prompt. A normal `/quit` returns 0.

| Exit code | Meaning |
|---|---|
| 0 | Scripts listed or searched, or a command was displayed for an existing or a new script. |
| 2 | Invalid input, lookup or model failure, or an interruption. Check the message. |
| 3 | More information is needed, or part of the question is not covered. |
| 4 | No script calculates this. The message says what differs. |

## Optional Linux worker check

From the project root, check the isolated Llama worker with a stub model.
It needs bubblewrap and a system Python 3.10+ under `/usr/lib`.

```bash
/usr/bin/python3 -Bs -W error -m unittest -v tests.check_llama_worker
```

This passed on the workstation. Real GGUF inference, GPU offload and Spider
still need a check.

## Offline tests

```bash
python -m unittest discover -s tests -t .
```

`ai_buddy check` runs the same tests and says in one line whether ai_buddy still fits your SNPs_buddy folder.
Run it after every `git pull` there, because the warnings and settings of the guided questions are written for the
scripts as they were.

The tests use invented data, fake models and the **current** scripts in the SNPs_buddy folder next to ai_buddy.
Without that folder many tests are skipped. If a test in `test_catalog.py` or `test_cohort.py` fails after a
`git pull` in SNPs_buddy, a script changed in a way that the guided questions do not know yet. A run without skipped
tests needs bubblewrap and the `ai_buddy` environment. `python -m unittest tests.check_writer_sdk` checks the
Claude client without a network connection.
