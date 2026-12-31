# Simplify what lab members see and do

## Done on 30 December 2026

Hendrikje approved all seven changes. They are built on the version that reads the live SNPs_buddy folder.

| Change | Result |
|---|---|
| 1. Short command | `ai_buddy "question"`, `ai_buddy` alone, and `ai_buddy scripts`. `ai_buddy --llama gpu --writer off` stays open for more questions and takes the thread count from the Slurm job. |
| 2. Plain questions | Low depth asks three numbered questions, with the effect of the last choice shown. No answer is filled in. |
| 3. No questions with one answer | Carrier counts need one `yes` instead of three answers. If missing depths count as low, the total is stated and not asked. |
| 4. Shorter answer | `NOT REVIEWED` and the warnings stand above the command. Job limits and conda setup need `--details`. |
| 5. Dead ends | Messages say what to do next, for example how to get a new script. |
| 6. Short help | `--help` shows six options and `--help-all` shows all. |
| 7. One guide per reader | `README.md` went from 924 to about 500 words. `docs/local.md` became `docs/using.md` and `docs/setup.md`. |

**Also fixed.** "Extract variants in APP with depth at least 20" gave a command that used 10 without saying so. ai_buddy now names
such a depth, and any option that the chosen script does not use. `--min-dp` is passed on to scripts that have `min_dp`.

**What to do once.** In an existing `ai_buddy` environment, run `pip install --no-deps -e .` in the ai_buddy folder. A new
environment has the short command already. `python -m ai_buddy ask` and `python -m ai_buddy catalog` keep working, with the same exit codes.
One difference: with `--llama` and no question, the program now stays open until `/quit`.

**How it was checked**

- All 125 tests passed and none were skipped, in an environment made from `environment.yml`, on the then-current SNPs_buddy checkout. They include the real sandbox.
- The three guided dialogues and the short command were also run by hand with invented files.
- `snp_buddies_env` could be created on the Linux test machine.
- Not tried: Spider, a real local model, a GPU, Claude, or running the shown commands. No lab member has read the new wording yet.
- The workshop notes have the new commands and answers, but they need a new rehearsal. The printed worksheet and the separate
  checklist are not in this folder and may still have the old wording.

# The proposal before these changes

30 December 2026. The "now" examples are real output, shortened.
The "proposed" examples are drafts, and the final wording differs in places.

## Fix first: the README examples no longer work with the newest SNPs_buddy

SNPs_buddy `main` moved two commits past the version that was reviewed, and `low_dp_counts.smk` changed.
A new user who follows the quick start gets the newest version. This is what happened when I tried it:

| README example | Result with the newest SNPs_buddy |
|---|---|
| "extract variants in APP" | Works, but the depth cutoff is not shown as a setting |
| Low depth, answering `yes`, `10`, `ignore`, `all` | Asks for a VCF path instead, refuses the answers and stops |
| Low depth without prompts (`--task low-depth --threshold 10 ...`) | Stops with an error |
| Preview of the 50% calculation (`--request-change`) | Stops with an error |

**A depth cutoff other than 10 cannot be set.** The new scripts have a `min_dp` setting, but ai_buddy does not
find it, because the scripts now read it through a helper file. Asking for "depth below 20" gives a command that still uses 10. ai_buddy does
say that no setting has the value 20, but pressing Enter continues anyway. Typing `min_dp=20` is refused.

Proposed: show and accept `min_dp`, and correct the README examples. The three guided low-depth questions return only after
a bioinformatician has reviewed the new script, as the project rules require.

**Rechecked later on 30 December**, after Hendrikje wrote that SNPs_buddy is fixed. The newest public version is still
the one from that afternoon, and the four examples give the same results. The scripts in SNPs_buddy do accept `min_dp`. What remains
is in ai_buddy: it does not find that setting, and its catalog and README still describe the older version.

**The change requests are being removed.** Hendrikje asked to keep this codebase only for ai_buddy, and the code thread is
taking out the route that publishes to SNPs_buddy, with `--request-change` and `--queue`. The fourth example above then
disappears instead of being repaired, and so do the operator guides in change 7.

**Decided by Hendrikje on 30 December:** ai_buddy always uses the live SNPs_buddy folder next to it, not a fixed version. This
replaces the proposal above to wait for a review before the guided low-depth questions return. The proposed split of work:

- The code thread removes the fixed version and makes ai_buddy find `min_dp` in the live scripts, with matching README facts.
- This proposal then covers changes 1 to 7 only. "Now" examples about a reviewed version, such as two in change 5, disappear.
- Without a reviewed version, no command can be called reviewed. Every command should then carry the `NOT REVIEWED` line, and
  warnings about known script problems should be checked against the live script before they are shown.
- The guided low-depth questions should pass the cutoff on as `min_dp`, so that any whole number from 1 works.

## Proposed changes, most useful first

### 1. One short command to start

| Now | Proposed |
|---|---|
| `python -m ai_buddy ask "extract variants in APP"` | `ai_buddy "extract variants in APP"` |
| `python -m ai_buddy` gives an error | `ai_buddy` asks "What would you like to calculate?" |
| `python -m ai_buddy catalog` | `ai_buddy scripts` |
| `python -m ai_buddy ask --llama gpu --writer off --session --timings --threads "${SLURM_CPUS_PER_TASK:-8}" --timeout 300 --gpu-layers -1` | `ai_buddy --llama gpu --writer off` |

The last one takes the thread count from the Slurm job, waits 300 seconds and stays open for follow-up questions by itself.
`--writer off` stays visible, because it decides whether a question can lead to a paid request. The old commands keep working.

### 2. Questions in plain words, with the effect of each answer

Now, for low depth (reviewed version of the script):

```text
Whole multi-sample VCF, one row per record, count and percentage with FORMAT/DP strictly below a threshold,
no other filters or sample subsets.
Does this describe your question and desired output? [yes/no]
Below how many reads is DP low? Use a strict integer cutoff.
For the count, ignore missing DP or count it as low? [ignore/low]
Divide by all samples or only those with reported DP? [all/observed]
```

Proposed:

```text
For each site in your VCF, I can count the samples with low read depth and give their percentage.
It uses the whole file and all samples. Is that what you need? [yes/no]

1 of 3  Below how many reads is the depth too low? For example, 10 means 0 to 9 reads.
2 of 3  Some samples have no depth at a site. Do they count as low? [no/yes]
3 of 3  Divide by all samples, or only by samples with a depth? [all/observed]
        Example with depths 8, 10 and missing, cutoff 10: all gives 1 of 3 (33%), observed gives 1 of 2 (50%).
```

- No answer is filled in for these three. They change the result, so the user still decides.
- "I don't know" keeps explaining the question.
- Similar wording for the other two guided questions: "sample list" instead of "manifest", "group" instead of "cohort label".

### 3. No questions with only one possible answer

Carrier counts asks two questions that accept one answer each (`[diploid]` and `[exclude]`), and prints its description twice.
Proposed is one confirmation:

```text
For each alternate allele, I can count the samples that carry it. A sample with 1/1 counts once.
This is only right if every sample has two copies (so not Y, MT, or X in males).
Missing and partly missing genotypes are left out. Is that what you need? [yes/no]
```

### 4. A shorter answer, with warnings before the command

Now, the command is followed by a block of long lines about the result, Slurm limits and conda. For a script that nobody
reviewed, the `NOT REVIEWED` warning is the very last line. Proposed for such a script:

```text
low_dp_counts.smk counts the samples with fewer than 10 reads at each site.
NOT REVIEWED: nobody checked this command. Try a small file first.
A sample without a depth does not count as low, but stays in the percentage.

Paste this in an empty folder:

  conda activate snp_buddies_env &&
  snakemake --jobs 1 ... --config vcf=/path/to/demo.vcf

Result: demo.low_dp_counts.tsv (chromosome, position, number of low samples, percentage)
Keep the terminal open until it finishes.
Add --details for job limits, conda setup and how to check the result.
```

Warnings that can change a conclusion always stay in the short version, such as the three for allele frequencies.
The full command is shown. It is only shortened here.

### 5. Every dead end says what to do next

| Now | Proposed |
|---|---|
| `Catalog lookup failed. low_dp_counts.smk or its environment differs on main from the reviewed version. Check it and update the catalog first.` | `low_dp_counts.smk was changed after it was reviewed, so this request cannot be prepared yet. Ask the ai_buddy maintainer to review the new version.` |
| `Local Llama requires bubblewrap (bwrap) with user namespaces.` | `The local model cannot start safely on this machine. Try a Spider compute node, or leave out --llama to use the questionnaire.` |
| `No exact match in the reviewed catalog. low_dp_counts.smk differs.` | `No reviewed script does this yet. The difference: samples without a depth would be left out of the percentage.` followed by the ways to get one |
| `Clarification stopped. No analysis was launched.` | `Stopped. Nothing was started.` |
| `Local questionnaire. No model used.` before every answer | Leave out. Say it only when a model **is** used. |

### 6. Short help

`ask --help` lists 32 options over several screens. Proposed: `--help` shows the six that most people need (`--vcf`, `--script`, `--set`,
`--details`, `--llama`, `--writer`) with two examples, and `--help-all` shows everything.

### 7. One guide per reader

The README and guides hold about 10,000 words. Someone who only wants to ask a question has to find their part in the
README (900 words) and the user guide (4,400 words), which also covers exit codes, model files and the spending ledger.

| Reader | Proposed file | Content |
|---|---|---|
| Everyone | `README.md`, about one page | Install, ask, run, privacy and cost warning |
| Lab members | `docs/using.md` | The three guided questions, other scripts, new scripts, reading the result |
| Who sets up models | `docs/setup.md` | CPU and GPU sessions, model files, all options, exit codes |
| Operator | `docs/operator/` | Handoff and publication, unchanged |

The workshop notes quote the current questions and exit codes. Update them together with changes 2 to 5, or move them to an archive.

## What stays the same

- The user confirms every choice that changes a number, and runs the command themselves.
- `NOT REVIEWED`, the privacy filter, the cost limits and the ten seconds before text goes to Claude.
- Exit codes and existing options, so saved commands keep working.

## Order of work

1. The live SNPs_buddy folder, `min_dp` and the README facts, in the code thread.
2. Wording (changes 2 to 5). Many tests check exact sentences, so those tests change too.
3. The short command and help (1 and 6).
4. The guides (7), last, so that they describe the final screens.

This overlaps with the [code review](simplify-code.md). Its change 4 puts each guided question in one place, which is best done
together with changes 2 and 3 here. Its change 6 is now under way and also makes the help shorter. The changes here should start from that result.

## What was checked

- Every "now" example except the GPU session was run on 30 December 2026 with invented files, with either the reviewed or the then-current SNPs_buddy checkout.
- All 219 tests on a separate copy: with the reviewed SNPs_buddy none failed and 11 were skipped. With the newest version
  5 did not pass (2 failures, 3 errors) and 11 were skipped.
- Not tried: a local model, Claude, a GPU, Spider, or any generated command. The dialogue for new scripts was only read in the code.
- No lab member has tried the proposed wording. Two or three people reading it aloud would be a good test.
