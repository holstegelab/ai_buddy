# Spider checklist before the first live use

30 December 2026, third version. This turns ["Before live use" in PLAN.md](../../PLAN.md#before-live-use) into steps to follow from top to bottom.
It matches ai_buddy with the short command `ai_buddy`, and **without** the route that published changes to SNPs_buddy. The steps for GitHub permissions, the
reviewer's email and saved requests are therefore gone.

**Nothing here has been run on Spider.** The commands were compared with the code and the guides. Anything marked **[GUESS n]** is
not confirmed by them, and is listed under [Guesses to confirm](#guesses-to-confirm).

## How to use it

| To allow | Finish | Until then |
|---|---|---|
| Existing SNPs_buddy scripts | Part 1 | |
| Existing scripts with help from the local model | Parts 1 and 2 | Leave out `--llama` |
| New scripts by the local model | Parts 1, 2 and 5 | Use `--writer off` |
| New scripts by Claude | Parts 1 to 5 | Do not load `ANTHROPIC_API_KEY` |

- Work in order. **If a step fails, stop there**, leave that use switched off and note the message.
- Use only the invented data below. Never put sample names, paths or patient details in a question.
- Tick a box only when you saw the pass yourself. A skipped test is not a pass.

**People you need**

- [ ] A lab member with a Spider login and GPU access
- [ ] An administrator of the lab's Claude Console (Part 3)
- [ ] A bioinformatician to judge the new scripts (Part 5)

**Every new terminal or job** starts in your ai_buddy checkout. Save its location for later steps.

```bash
export AI_BUDDY_ROOT="$PWD"
conda activate ai_buddy
export TEST="$HOME/ai_buddy_golive"
mkdir -p -m 0700 "$TEST"
```

---

## Part 1. Installation, offline tests and one existing script

### 1.1 The neighbouring folders are there (login node)

```bash
ls -d ../SNPs_buddy/.git ../llama/conda-env/bin/python
ls -lh ../llama/models/
conda env list
ai_buddy --help
```

- [ ] **Pass:** both paths exist. The models folder has `Llama-3.2-3B-Instruct-Q4_K_M.gguf` (CPU) and `Qwen3.8-27B-Q6_K.gguf` (GPU).
  The environments `ai_buddy` and `snp_buddies_env` are listed, and `ai_buddy --help` shows a short help text.

| If it fails | Do this |
|---|---|
| No SNPs_buddy | `git clone --branch main https://github.com/holstegelab/SNPs_buddy.git ../SNPs_buddy` |
| No `ai_buddy` environment | `conda env create -f environment.yml` |
| `ai_buddy: command not found` | The environment is older than the short command. Run `pip install --no-deps -e .` once in this folder. It adds the folder `ai_buddy.egg-info`, so you need write access. Without it, ask the owner of the folder, or type `python -m ai_buddy` wherever this page says `ai_buddy`. |
| No `snp_buddies_env` | `conda env create -f ../SNPs_buddy/envs/snp_buddies.yaml`. It worked on a Linux test machine but has not been tried on Spider. If it fails, ask the maintainer about its channels `default` and `defaults`. |
| No Qwen model | Follow [the larger GPU model](../setup.md#the-larger-gpu-model). Without it, the GPU preset uses the 8B Llama if that is there. |
| No `../llama/conda-env` | Ask the maintainer of `../llama`. CPU mode still works. |

### 1.2 SNPs_buddy is up to date (login node)

ai_buddy always uses the scripts in this folder as they are now.

```bash
ai_buddy scripts; echo "exit code $?"
git -C ../SNPs_buddy status --short --branch
git -C ../SNPs_buddy rev-parse HEAD
git ls-remote https://github.com/holstegelab/SNPs_buddy.git refs/heads/main
```

- [ ] **Pass:** exit code 0 and a list of scripts that includes `low_dp_counts.smk` with `Guided questions`. The last two lines show the
  same commit, and `status` lists no changed files.
- [ ] Write down the commit you tested: ______

**If it fails:** `Cannot read the SNPs_buddy scripts` means that the folder is missing or unreadable. With an older commit, run `git -C ../SNPs_buddy pull` and repeat. With changed files, ask who is working on them. If
`low_dp_counts.smk` has no `Guided questions`, its settings changed and ai_buddy needs a look by the maintainer.

### 1.3 Start a small job for the tests

```bash
srun --partition=short --nodes=1 --ntasks=1 --cpus-per-task=4 --mem=16G \
  --time=01:00:00 --pty bash -il
```

- [ ] **Pass:** you get a prompt on another machine (`hostname`). Repeat the start lines above.

**If it fails:** look at `sinfo -p short` and `squeue --me`. This partition allows two jobs per person.

### 1.4 The sandbox works (inside the job)

```bash
python -c "from ai_buddy.newscript import check_sandbox; check_sandbox(); print('sandbox works')"
```

- [ ] **Pass:** `sandbox works`.

**If it fails:** check that `which bwrap` points into the `ai_buddy` environment. If it does, user namespaces are probably disabled on that
node, so ask Spider support. Without a sandbox, neither Llama nor new scripts can run. Stop here.

### 1.5 All offline tests pass with nothing skipped (inside the job)

```bash
python -m unittest discover -s tests -t .
python -m unittest tests.check_writer_sdk
```

- [ ] **Pass:** both end with `OK` and **no** `skipped`. On 30 December the first ran 125 tests. Neither contacts Claude.

| If it fails | Do this |
|---|---|
| `OK (skipped=…)` | Not a pass. Repeat with `-v` to see why. The usual causes are no SNPs_buddy folder, no working sandbox or the wrong environment. |
| `FAIL` in `test_catalog.py` or `test_cohort.py` | A SNPs_buddy script changed in a way that the guided questions do not know yet. Give the output to the maintainer. |
| Any other `FAIL` or `ERROR` | Save the output, give it to the maintainer and stop. |

The extra [worker check with a stub model](../setup.md#optional-linux-worker-check) is optional. It skips when the system Python is not
3.10 or newer under `/usr/lib`, which may be so on Spider **[GUESS 1]**. Part 2 tests the real worker.

### 1.6 One existing script gives the right table (login node)

This step is not in PLAN.md. It is here because `snp_buddies_env` has not been tried on Spider, and every
command for an existing workflow needs it.

```bash
{
printf '##fileformat=VCFv4.2\n##contig=<ID=chr1,length=1000>\n'
printf '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
printf '##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Read depth">\n'
printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
  '#CHROM' POS ID REF ALT QUAL FILTER INFO FORMAT A B C \
  chr1 101 . A G . PASS . GT:DP 0/1:8 0/0:10 1/1:. \
  chr1 102 . T C . PASS . GT:DP 0/1:. ./.:. 0/0:. \
  chr1 103 . A C . PASS . GT:DP ./.:0 0/1:9 0/0:14
} > "$TEST/depth.vcf"
ai_buddy --task low-depth --threshold 10 --missing ignore \
  --denominator all --vcf "$TEST/depth.vcf" --non-interactive
mkdir -p "$TEST/run_depth" && cd "$TEST/run_depth"
```

Paste the command that ai_buddy printed under `NOT REVIEWED`. That label is normal for every command. It submits a small Slurm job and waits, so keep the terminal open. The first run also builds an environment. Then

```bash
cat depth.low_dp_counts.tsv
```

- [ ] **Pass:** exactly these rows. The columns are chromosome, position, samples below 10 reads, and their share of all samples.

```text
chr1	101	1	33.33%
chr1	102	0	0.00%
chr1	103	2	66.67%
```

| If it fails | Do this |
|---|---|
| The environment cannot be built or activated | Ask the SNPs_buddy maintainer about the channels `default` and `defaults`. |
| The Slurm job fails | Read the log that Snakemake names. |
| Other numbers | Stop. Give the table and the commit from step 1.2 to the maintainer. |

---

## Part 2. Real model runs

### 2.1 Llama on a CPU

```bash
srun --partition=normal --nodes=1 --ntasks=1 --cpus-per-task=8 --mem=16G \
  --time=02:00:00 --pty bash -il
```

Run the start lines, then

```bash
ai_buddy --llama cpu --writer off --timings
```

Without a question, ai_buddy stays open for one question after another. At `Question`, type `How does heterozygosity differ between samples?` This invented question matches no guided question, so the
model has to load. Answer `no` if a script or calculation is offered. Then type `/quit`.

- [ ] **Pass:** a line such as `Llama match took … s` appears, without `gave no usable answer`. The session returns to `Question` and `/quit` ends it normally.
- [ ] Write down the reply time: ______ s

### 2.2 Llama on a GPU

```bash
srun --partition=gpu_a100_22c --gpus=a100:1 --nodes=1 --ntasks=1 \
  --cpus-per-task=8 --mem=48G --time=02:00:00 --pty bash -il
```

Run the start lines, then

```bash
nvidia-smi
../llama/conda-env/bin/python -c "import llama_cpp as l; print(l.__version__, l.llama_supports_gpu_offload())"
ai_buddy --llama gpu --writer off --timings
```

Ask the same question and quit with `/quit`.

- [ ] **Pass:** `nvidia-smi` shows an A100. The version is 0.3.38 or newer, followed by `True`. The session prints `GPU offload verified. N/N layers on GPU.` with **two equal numbers**.
- [ ] No line says that a smaller model is used. If one does, note that you tested the 8B model, not Qwen.
- [ ] Write down the reply time: ______ s

| Message (CPU or GPU) | Do this |
|---|---|
| `Local Llama timed out` | Every reply already gets 20 minutes, including loading. Check the allocation first. Then repeat once with `--timeout 3600`. |
| `GPU offload could not be verified` | The CUDA build or the allocation is wrong. Check the version line above. |
| `This machine has no GPU` | You are not in a GPU job. Check `hostname` and `nvidia-smi`. |
| `Local Llama failed` | Check step 1.4 and the model file. For Qwen, the runtime must be 0.3.38 or newer. To separate the causes, add `--model ../llama/models/Meta-Llama-3.1-8B-Instruct-Q5_K_M.gguf`. |
| `gave no usable answer` | Repeat once. If it happens again, this model is not good enough for this job. |

### 2.3 Check what the jobs used

Type `exit` to release each job. Then, with its number,

```bash
sacct -j JOB_NUMBER --format=JobID,Partition,AllocCPUS,Elapsed,MaxRSS,State,ExitCode
```

- [ ] **Pass:** `MaxRSS` stays below the memory you asked for and no state says `OUT_OF_MEMORY`. **If not,** ask for more memory next time.

---

## Part 3. Claude access and the spending limit

### 3.1 Set the limit first (Console administrator, in a browser)

Verify [the shared ledger](../setup.md#shared-claude-budget) and both storage locations in part 4 before enabling Claude. Keep the Console limit as a second check.

1. Open the [Claude Console](https://platform.claude.com/) and make a workspace only for ai_buddy.
2. In that workspace, set a **monthly spending limit**. The plan allows $100 for the whole lab, so start at $100 or lower **[GUESS 2]**. The menu names may differ **[GUESS 3]**.
3. Create an API key **inside that workspace**, not in the default one.
4. Check that there are credits, and that the organisation allows Claude Opus 5.6. This model needs 30-day data retention and is refused under zero data retention.

- [ ] **Pass:** the administrator shows you the limit on the workspace page, and the key is listed under the same workspace. Limit: $______ Date: ______

**If it fails:** if the limit cannot be set, do not hand out a key. Keep using `--writer local`.

A spending limit cannot be proven without spending up to it, so this check is by eye.

### 3.2 The compute node can reach Claude (inside a job, no key needed)

```bash
curl -sS --noproxy api.anthropic.com -o /dev/null -w '%{http_code}\n' https://api.anthropic.com/v1/models
```

- [ ] **Pass:** `401`. The connection works and Claude asks for a key.

**If it fails:** `000` or a timeout means that this node has no direct internet access. ai_buddy ignores proxy settings on purpose, so a proxy does not help. Ask Spider support, or use another node type.

### 3.3 The key works (free)

This way the key does not end up in your command history. Paste it at the invisible prompt and press Enter.

```bash
read -rsp 'API key: ' ANTHROPIC_API_KEY; echo; export ANTHROPIC_API_KEY
python -c "
from ai_buddy.agents import RATES
from ai_buddy.client import hosted_client
with hosted_client(authorized=True) as client:
    if client is None: raise SystemExit('no client')
    print(client.models.retrieve(RATES.model).id, 'input', RATES.input_usd, 'output', RATES.output_usd)"
```

- [ ] **Pass:** `claude-opus-5-6 input 4 output 20`.
- [ ] These amounts, in dollars per million tokens, equal the prices on Anthropic's current pricing page. They matched a price list of 10 December 2026.

| If it fails | Do this |
|---|---|
| `no client` | The key is not loaded, `ANTHROPIC_CUSTOM_HEADERS` is set, or this is not the `ai_buddy` environment. |
| `AuthenticationError` | The key is wrong or revoked. |
| `NotFoundError` or `PermissionDeniedError` | The workspace may not use this model. Ask the Console administrator. |
| Prices differ | Do not use Claude until a maintainer updates `RATES` in `ai_buddy/agents.py`. |

### 3.4 The built-in limit stops a request (free)

Run this in the GPU job of step 2.2 with the key loaded.

```bash
AI_BUDDY_MONTHLY_USD=0 ai_buddy --llama gpu --writer claude \
  "How many heterozygous genotypes does each sample have?"
```

Answer `no` to existing scripts, press Enter for suggestions, and let the ten seconds pass.

- [ ] **Pass:** it stops with `The personal or shared monthly allowance cannot cover this call.` The check comes before anything is sent.

**If it does not stop:** press Ctrl-C, run `unset ANTHROPIC_API_KEY` and report it. Do not continue with Claude.

---

## Part 4. The spending ledger (Claude only)

ai_buddy keeps what you spent in `~/.ai_buddy/ledger.sqlite3`. PLAN.md asks for a persistent private disk. Your home folder is kept
after a job, but it is probably a shared network disk **[GUESS 4]**. If file locking does not work there, two jobs could spend the same money.

In terminal 1:

```bash
mkdir -p -m 0700 "$HOME/.ai_buddy" && ls -ld "$HOME/.ai_buddy" && df -hT "$HOME"
python -c "
import sqlite3, time
from pathlib import Path
db = sqlite3.connect(Path.home() / '.ai_buddy/locktest.sqlite3', isolation_level=None)
db.execute('BEGIN EXCLUSIVE'); print('locked for 60 seconds', flush=True); time.sleep(60)"
```

Within that minute, in terminal 2 on **another node**:

```bash
python -c "
import sqlite3
from pathlib import Path
db = sqlite3.connect(Path.home() / '.ai_buddy/locktest.sqlite3', timeout=2, isolation_level=None)
db.execute('BEGIN EXCLUSIVE'); print('NOT PROTECTED')"
```

- [ ] **Pass:** the folder shows `drwx------`, and terminal 2 stops with `database is locked`.

Afterwards run `rm ~/.ai_buddy/locktest.sqlite3`.

**If the folder is not private:** run `chmod 700 ~/.ai_buddy`. **If it prints `NOT PROTECTED`:** keep Claude disabled and ask
the maintainer for storage with working locks. Repeat the lock check on a temporary test database beside the shared ledger.

---

## Part 5. New scripts on questions with known answers

### 5.1 Make a small invented file

```bash
{
printf '##fileformat=VCFv4.2\n##contig=<ID=chr1,length=1000>\n##contig=<ID=chr2,length=1000>\n'
printf '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
  '#CHROM' POS ID REF ALT QUAL FILTER INFO FORMAT A B C D \
  chr1 101 . A G . PASS . GT 0/1 0/0 1/1 ./. \
  chr1 202 . C T . PASS . GT 0/1 ./. 0/0 ./. \
  chr1 303 . G A,T . PASS . GT 1/2 0/1 0/2 0/0 \
  chr2 404 . T C . PASS . GT 0/0 0/1 1/1 ./. \
  chr2 505 . A C . PASS . GT '1|0' '0|0' '0|1' '0|0'
} > "$TEST/invented.vcf"
grep -vc '^#' "$TEST/invented.vcf"
```

- [ ] **Pass:** `5`. **If not,** paste the whole block again.

### 5.2 Two short questions with each writer

Use the GPU job of step 2.2. Each run usually takes several minutes, so ask for a longer `--time` if needed. Do both with
`WRITER=local` first. For Claude, load the key as in step 3.3 and repeat with `WRITER=claude`.

**The Claude runs cost money.** Each question stops before $5, and the second line stops you at $20 for this month.

```bash
export WRITER=local
export AI_BUDDY_MONTHLY_USD=20
new() { ai_buddy --llama gpu --writer "$WRITER" "$@"; echo "exit code $?"; }

new --vcf "$TEST/invented.vcf" "What percentage of genotypes is missing for each sample?"
new --vcf "$TEST/invented.vcf" "Count the carriers of each alternate allele"
```

- If it offers an existing script, answer `no`. You are testing the writer.
- Read each question about a choice. For the first one, divide by all 5 records.
- With Claude, **read the text on screen before the ten seconds are over**. Press Ctrl-C if it shows anything private.

A successful run ends with exit code 0 and an `sbatch` command. Paste those lines in a terminal on the **login node**, follow the job
with `squeue --me`, and open the `.tsv` in the folder that was printed. Do not show the expected answers to the model.

| Sample | Missing genotypes, of 5 |
|---|---:|
| A | 0 = 0% |
| B | 1 = 20% |
| C | 0 = 0% |
| D | 3 = 60% |

| Position | ALT | Carriers |
|---|---|---:|
| chr1 101 | G | 2 |
| chr1 202 | T | 1 |
| chr1 303 | A | 2 |
| chr1 303 | T | 2 |
| chr2 404 | C | 2 |
| chr2 505 | C | 2 |

- [ ] **Pass, local:** both tables match. Another column order, or 0.2 instead of 20%, is fine if the unit is stated.
- [ ] **Pass, Claude:** both tables match. Costs printed: $______

| If it fails | Do this |
|---|---|
| `No script was prepared` | Read `reason.txt` and `log.tsv` in the `unfinished…` folder under `~/ai_buddy_scripts/`. The tool stopped safely, but count it as a fail. |
| A wrong number | **The most serious result.** Keep the folder, give it to the maintainer and do not allow this writer. |
| `An earlier call … has no confirmed cost yet` | Look up the charge in the Console and [record it](../using.md#what-claude-receives). Never assume zero. |
| `This request would pass $5` or `Your monthly allowance … is used up` | Stop and look at the costs. Do not raise a limit just to finish a test. |
| The Slurm job failed | Read `<name>.<job number>.log` in the script folder. |

### 5.3 The six trial questions

The short questions show that the chain works. The [trial questions](trial-questions.md) test whether the scripts can be trusted.

- [ ] **First,** a bioinformatician confirms the choices C1 to C11 on that page. Without this, a match proves little.

For each question and each writer, follow [how to run a trial](trial-questions.md#how-to-run-a-trial): ask it exactly as written, and
answer only from its agreed answers. Use `new "…"` from step 5.2 without `--vcf`, press Enter when it asks for a path, and run the
finished script by hand on the trial file. For Q1, in the folder of the new script:

```bash
Q="$AI_BUDDY_ROOT/docs/results/trial-questions/Q1_heterozygous_calls"
python -I -B NAME.py --help
```

Fill in the option names that `--help` shows, with `$Q/input.vcf` as input and `result.tsv` as output. Then compare from the ai_buddy folder.

```bash
cd "$AI_BUDDY_ROOT"
python -c "import sys; from pathlib import Path; from ai_buddy.newscript import same_table; \
print('SAME' if same_table(*(Path(p).read_text() for p in sys.argv[1:])) else 'DIFFERENT')" \
  "$Q/expected.tsv" /path/to/result.tsv
```

Write `pass`, `silent choice`, `fail` or `no script`, as defined on the trial page.

| | Local model | Claude | Claude cost |
|---|---|---|---|
| Q1 heterozygous | | | $ |
| Q2 transitions | | | $ |
| Q3 reliable genotypes | | | $ |
| Q4 read balance | | | $ |
| Q5 regions | | | $ |
| Q6 X chromosome | | | $ |

- [ ] **Pass:** no wrong table on any question. This bar is the one suggested on the trial page, and the bioinformatician sets the final one.
- [ ] A bioinformatician has read the scripts and each `about.md`. Name: ______ Date: ______

**If it fails:** keep that writer switched off (`--writer off`, or no API key). The other writer can still pass by itself.

### 5.4 What Claude received and what it cost

Run this in each folder of a Claude run.

```bash
grep -nEi "$USER|/home|/project|invented\.vcf" sent_to_claude.txt || echo "no user name or path found"
```

- [ ] **Pass:** `no user name or path found`, and nothing private when you read the whole file yourself.
- [ ] The Console shows about the same total as the printed costs added up. The usage page can lag behind.

**If it fails:** run `unset ANTHROPIC_API_KEY`, keep the file private and tell the maintainer. If the costs differ clearly, do not
continue until the difference is explained.

---

## Part 6. Go or no-go

First clean up with `unset ANTHROPIC_API_KEY`. Keep the key in the lab's password manager, never in this folder.

| Item | Passed | By | Date |
|---|---|---|---|
| 1. Offline tests, nothing skipped | ☐ | | |
| 1. Existing script gives the right table | ☐ | | |
| 2. Real Llama on CPU | ☐ | | |
| 2. Real Llama on GPU | ☐ | | |
| 3. Claude limit, key and prices | ☐ | | |
| 4. Ledger is private and locked | ☐ | | |
| 5. Known answers, local model | ☐ | | |
| 5. Known answers, Claude | ☐ | | |

- [ ] **Existing scripts:** go / no-go. Name: ______
- [ ] **New scripts by the local model:** go / no-go. Name: ______
- [ ] **New scripts by Claude:** go / no-go. Name: ______

Repeat step 1.5 after each `git pull` in SNPs_buddy, and Parts 2 and 5 after a change of model.

---

## Guesses to confirm

| # | Guess | Who can confirm |
|---|---|---|
| 1 | The system Python on Spider may be too old or in another place for the optional worker check. | Run it and look for `skipped` |
| 2 | $100 is the right Console limit. PLAN.md gives $100 per month for the lab but does not name the Console amount. | Georgii or the budget holder |
| 3 | Names of menus in the Claude Console. | Console administrator |
| 4 | Home folders on Spider are a shared network disk. | `df -hT "$HOME"` in Part 4, or Spider support |

Resources and times in the commands are cautious starting points, not measurements.

## What was checked for this page

- Options, messages, exit codes and limits were compared with the ai_buddy code of 30 December 2026, 19:54 UTC.
- All code blocks passed a syntax check. Both invented VCFs, the lock test on one machine and the zero-dollar stop were tried offline.
  The expected answers were calculated separately from ai_buddy, and `verify.py` agreed with all six trial tables.
- The offline tests ran on a copy without SNPs_buddy or bubblewrap: 125 tests, no failures, 70 skipped. That is why step 1.5 matters.
- `ai_buddy scripts`, the short help and the carrier command without a model were run on a copy after `pip install --no-deps -e .`.
- Not tried: everything that needs Spider, a model, a GPU, SNPs_buddy or Claude.
