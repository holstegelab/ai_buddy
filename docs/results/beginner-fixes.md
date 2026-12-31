# Easier for beginners, and the size of the code

Written 31 December 2026, after the request "optimize user experience and reduce codebase".
The work follows the review plan of the same day, which named each problem with a number. Those numbers are used here.

## In short

- **The seven problems that could damage a file or give a wrong result are fixed.** One of them only in part.
- **A beginner is stopped in far fewer places.** 16 of the 17 items are done, the last one in part.
- **The code did not get smaller.** It went from 4,577 to 4,767 lines. 294 lines were removed and 484 were added, because the fixes need code. A real reduction means removing a feature, which is your choice. See [the size of the code](#the-size-of-the-code).
- 130 tests pass, without skipped tests, with the neighbouring SNPs_buddy checkout. There were 125.
- Nothing was tried on Spider, with a real model or with a real Claude call.
- The changed files are in the project copy and in the Git folder on Spider since 31 December, 12:13 CET. They are not committed. What is left to do on Spider is in the local review plan: remove `tests/test_carriers.py`, run `pip install -e .` and `ai_buddy check`, and complete the commit.

## What a user notices

| Before | Now |
|---|---|
| `ai_buddy extract variants in APP` gave "unrecognized arguments" | Words without quotes are one question |
| `--vcf demo.vcf` was refused after four answered questions | Options are checked before the first question. A name in the current folder or below `~` is completed, and the full path is shown |
| A threshold of `0` was accepted and refused at the end | Each answer is checked when it is given |
| Low depth never asked for the VCF, so the command held `/path/to/demo.vcf` | It asks for the VCF last. Enter still leaves the placeholder |
| A mistyped path gave a command without a remark | "Check this: … is not on this machine" |
| "These words would have no effect: like, exome, data" | Words that only describe the data are not named, and the sentence says what to answer |
| Two of three low-depth questions ended in "no script does this" after answering | Each question says which answer the existing script supports |
| "How many people carry each variant?" offered `Extract_SNPs.smk` | It says at once that no script counts carriers, and why allele frequencies differ |
| One common word, such as "variant", was enough to offer a script | Two words of a name or title have to match. Otherwise: "No script fits your question well. These come closest." |
| Arrow keys and Tab did not work at a prompt | They work, and Tab completes a file name |
| A wrong path repeated one sentence five times | It says what is wrong: not in this folder, wrong ending, or no name before the `=` |
| Another threshold named the result `my.low_dp_counts.*.tsv` | `my.low_dp_counts.dp_lt_20.tsv`, read from the SNPs_buddy README |
| A script started with README bullets full of code marks | Title and settings first. The README bullets come with `--details` |
| The same script got 2 cores through a guided question and 4 through `--script` | One default per script |
| A dead end first advised `--llama gpu` | "Ask a bioinformatician" comes first. A model is named only when one is set up |
| `--timeout` had a default of 120 without effect | The default is 1200, and the help says what it is for |
| Recording a Claude charge needed a `python -c` line and an `sqlite3` query | `ai_buddy costs` shows the spending and gives the command to type |

## Plan part 1: wrong results and damaged files

| # | Status | What was done | What is left |
|---|---|---|---|
| 1.1 | Done | A result is refused if it has the path or the file name of something the script reads, or if that file is already there. Links are followed. | A result given without a folder cannot be looked up, because the folder where the job will run is not known. The guided group comparison still writes a fixed `cohort_af.tsv`. The command says to run in an empty folder. |
| 1.2 | Done | `--script` with one of the two guided scripts runs the checks of its guided question. The group comparison also reads the sample lists. A batch command stops with code 3. | With a setting outside the guided questions, such as a region, the word check is skipped. Its words would all be named otherwise. |
| 1.3 | Done | See the table above. | |
| 1.4 | Done | See the table above. | |
| 1.5 | In part | `ai_buddy check` runs the tests on the SNPs_buddy folder and says in one line whether ai_buddy still fits it. | A "last checked" date next to the warnings was not built. The guide says to run the check after every `git pull` in SNPs_buddy. |
| 1.6 | Done | A Claude reply may be 24,000 tokens, twice as before. A reply that is cut off or has the wrong form is named as such. | Not tried with a real call. |
| 1.7 | Done | `ai_buddy costs`, with `--charged CALL AMOUNT` and `--approve REQUEST AMOUNT`. The stop messages point to it. Other capitals, punctuation or word order no longer start a new $5 limit. | A question in really different words still starts a new limit. The monthly limit of $20 bounds that. |

`docs/using.md` now says that `claude-opus-5-6` is only offered with 30 days of data retention.

## Plan part 2: where a beginner got stuck

Done: 2.1 to 2.4 and 2.6 to 2.17. Item 2.18 belonged to the old version in the Git folder, which is gone.

In part: 2.5. The list of ordinary words is longer and the sentence is friendlier. The principle is unchanged: every word that ai_buddy does not know is named, because a list of conditions that it cannot apply is never complete. A person can answer `yes` to continue.

## Plan part 3: simpler code

| # | Status | What was done |
|---|---|---|
| 3.1 | Done | A guided question was spread over nine tables. There are two now: one record per calculation and one per question. `ask()` no longer checks by hand which option belongs to which calculation. Its complexity score went from 47 to 26. |
| 3.2 | Not done | `__main__.py` is still one file, and longer: 1,245 lines. Its largest function was cut into three, from a score of 45 to 22. Splitting the file moves code without removing any, so the fixes went first. |
| 3.3 | Done | `--ploidy`, `--missing-gt` and the old name `catalog` are gone. |
| 3.4 | Done | The carrier question lost its options, word lists and checks. Its definition is kept as the start of a new script. This was the choice with the least code. The version before it is in the backup. |
| 3.5 | Not done | The three hardest functions in `library.py` are unchanged. |
| 3.6 | In part | The list used as a default value is gone, and `record_approval` has a caller. Small functions made inside loops and long lines are left. |
| 3.7 | Kept | The safety barriers were not touched. |

## The size of the code

| | Before | Now |
|---|---|---|
| Python code in `ai_buddy/` | 4,577 lines | 4,767 lines |
| Tests | 125, 2,716 lines | 130, 2,793 lines |
| README | 473 words | 547 words |

Removed: the guided carrier question, two one-value options, the old command name, seven of the nine tables and a path check that existed twice. Added: the overwrite guard, the shared checks for `--script`, path completion, the two new commands and the spending overview.

The code can only get clearly smaller by removing something that it does. These are the candidates, with what each costs:

| Remove | Lines, about | You lose |
|---|---|---|
| Claude as writer, with the spending ledger and `ai_buddy costs` | 500, and 270 lines of tests | New scripts on a node without GPU. The local model on a GPU stays. |
| The open session with follow-up questions, and the local model's restating of a question | 60 | One model load per question instead of one per session |
| The options `--model`, `--runtime`, `--threads` and `--gpu-layers` | 30 | Trying another model without changing the code |

**Decided on 31 December 2026:** keep all features for now. Decide again after the first trial on Spider, when it is known which writer works there.

## Decisions taken without asking

They are easy to change back. The version before this work is `backups/ai_buddy-before-plan-fixes-2026-12-31.tar.gz` in the project files.

1. The carrier question is no longer guided (3.4).
2. In batch mode, `--script` stops when the question holds a condition that the script does not apply. The plan recommended this.
3. `ai_buddy check` runs all tests and takes a few seconds. It tests the folder next to ai_buddy, not another one given with `--repo`.

## For other threads

- `docs/results/spider-checklist.md`: one command used `--task carriers --ploidy diploid --missing-gt exclude`, which no longer exists. It now asks "Count the carriers of each alternate allele". Nothing else in that file was changed. Its low-depth steps get one more prompt, for the VCF.
- `docs/workshop.md`: the carrier step no longer needs a `yes`. The workshop needs a new rehearsal anyway.

## How this was checked

- All 130 tests, in the conda environment from `environment.yml`, with the sandbox and without skipped tests.
- `tests.check_writer_sdk`, which checks the request against the installed Claude client without a network connection.
- Each row of the table "What a user notices" was typed as a command with invented files. The Tab key was tried in a real terminal session.
- Not checked: Spider, a real local model, a real Claude call. No printed analysis command was run.
