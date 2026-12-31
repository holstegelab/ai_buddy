# Simplification of ai_buddy

## Done on 30 December 2026

Hendrikje asked to keep this codebase only for ai_buddy, to remove SNPs_buddy from it and to always use the version in
the folder next to it. Taking out the publishing pipeline is how this thread read that request.

| Change | Result |
|---|---|
| No fixed SNPs_buddy version | `catalog.yaml`, the commit number and the checksums are gone. Each question reads the scripts in the folder next to ai_buddy as they are now. |
| `min_dp` is found | Also when a workflow reads it through `get_min_dp()` in `constants.py`. Low depth now works with any threshold, and the shown file names follow it. |
| Publishing pipeline removed | 11 modules with their tests, `docs/handoff.md` and `docs/publication.md` |
| One Llama protocol, no test-only code | Changes 1 to 3 of the review below |

The Python code went from 7,357 to 4,475 lines, and the tests from 5,318 to 2,654.

**What users notice**

- `--request-change`, `--queue` and `--catalog FILE` no longer exist. Other commands and exit codes stay.
- Every command ends with `NOT REVIEWED`, also for low depth and cohort frequencies, because no version is fixed.
- Carrier counts still ask for the definition. SNPs_buddy has no script for it, so the answer is exit code 4 or a new script.
- A setting that the guided questions do not ask about is named below the command, so a new one is noticed.
- If SNPs_buddy renames a setting that a guided question fills in, the script is read like any other.

**How it was checked**

- 120 tests on the current SNPs_buddy checkout, none failed and none skipped. They include the real sandbox.
- The low-depth workflow ran with Snakemake 7 and bcftools 1.17 on an invented VCF, with the settings that ai_buddy printed.
  Thresholds 10 and 11 gave the expected 33.33% and 66.67%.
- The Claude client and the Llama worker were checked with invented replies. No real model, GPU, Spider job or Claude call was used.
- The tests read the live scripts. If one fails after a `git pull` in SNPs_buddy, a guided question needs an update.

**Notes that were in the removed list and belong in SNPs_buddy**

- `Sample_by_samplename.smk` was noted to stop on the cluster with several samples, because of the comma in the names.
  The script has not changed since. This was not tested again.
- `cohort_af_pvalues.py` still counts `0/2` at a site with one ALT wrongly and gives too large values for very small p-values.
  The tests confirm both. ai_buddy still warns about them.

**Still open:** changes 4 and 5 below, and the wording and guides in [simplify-user-experience.md](simplify-user-experience.md).
The [Spider checklist](spider-checklist.md) still describes the removed steps.

# The review before these changes

30 December 2026. Line numbers and file names are those before the changes.

One third of the code (2,419 of 7,357 lines) serves an operator-only route that can publish two fixed changes
to SNPs_buddy. Whether to keep that route is the biggest simplification choice. Changes 1 to 5 are worth making either way.

## Recommended changes, in order

| # | Change | Gain | Risk |
|---|---|---|---|
| 1 | Move the sandbox and reply-reading helpers into their own files | `ask` stops loading 5 pipeline modules | Low, tried on a copy |
| 2 | Use one Llama protocol instead of three | Roughly 100 lines (estimate) | Low to medium, needs a real worker check |
| 3 | Remove code that only tests or never-written records use | Roughly 30 lines (estimate) | Low |
| 4 | Describe each guided question in one place | Replaces 9 parallel tables, shortens `ask()` | Medium |
| 5 | Split the two largest files by job | Easier to read, no fewer lines | Low |
| 6 | Decide whether to park the shared-change pipeline | Up to about 2,400 lines, plus about as many test lines | Your decision |

### 1. Separate the shared helpers

- `newscript.py` imports `_sandbox` and `_execute` from `review.py`. `agents.py` imports `_text` and `_usage` from
  `handoff.py`. All four are private helpers of the publishing pipeline.
- As a result, every `ask` also loads `review`, `handoff`, `branch`, `base` and `carrier_checks`.
- Move them to `sandbox.py` (about 95 lines) and `messages.py` (about 47 lines). On a scratch copy the five modules
  were no longer loaded, and the tests gave the same result as before.
- This also makes change 6 possible without touching new scripts.

### 2. One Llama protocol

`llama.py` has three ways to ask the model something:

- `Session.agent()`, which takes any instructions and schema. New scripts and script matching use it.
- `Session.ask()`, with its own prompt, schema, parser and `Clarification` class. Only `_suggestion()` in
  `__main__.py` uses it.
- `agent_reply()`, a one-shot process with its own roles and size limits. Only the pipeline uses it.

Make the second an ordinary role in `agents.py`. Let the third open a fresh `llama_session` and call `agent()`, which
still gives each reviewer a new process. Then `_exchange`, `_invoke`, `_ROLES` and the non-session branches can go.

### 3. Code without a real user

- `Ledger.reserve(cap=...)` and `Ledger.finish(cost=...)` are passed only by tests. Real calls use rates and tokens.
- `review.run_synthetic()` is called only by tests.
- `Publication.previous` and `earlier` exist as two fields to read older receipts. PLAN.md says nothing has run live, so
  one `superseded` tuple should be enough. Check first that no receipts were saved.
- `docs/workshop.md` holds rehearsal notes for one session. Consider moving it out of the package documentation.

### 4. One description per guided question

- Each guided question is spread over `SCOPES`, `SCRIPTS`, `QUESTIONS`, the three `*_CHOICES` tables, `ALLOWED`,
  `NUMBERS` and `HELP`, and again in the command-line options.
- Allowed values are repeated too. `NA/skip/zero` is written out in four places.
- `ask()` checks by hand which options belong to which question. Its complexity score is 53, where 10 is a common limit.
- One small record per question (script, scope, choices, allowed values, help, function to run) could generate the
  options, the prompts and those checks.

### 5. Split the two largest files

- `__main__.py` (1,058 lines) into the command line, the guided questions and the library dialogue.
- `library.py` (753 lines) into reading scripts, matching a question and building the command. `_program()` and
  `_with_readme()` are its hardest functions, with scores of 66 and 45, so break those up as well.

### 6. The shared-change pipeline

These modules are `handoff`, `branch`, `base`, `review`, `publication`, `github`, `notifications`, `documentation`,
`rollout`, `carrier_checks` and `queue`.

- They support exactly two changes: observed depths in the low-depth script, and the carrier count script.
- The differences between those two are written as about 40 separate `if` checks across 12 files.
- `ask` can only preview or save a request for it. An operator runs all other steps by hand from Python.
- PLAN.md says it is tested offline only.
- Since 30 December the agent team drafts new scripts for any question, so two systems now answer "no script fits".

| Option | Consequence |
|---|---|
| **Park it (suggested)** | Move it to a separate folder or branch. Pull requests, review requests and emails are then done by hand. `--request-change` and `--queue` go too. |
| Keep it | Put it in a subfolder and describe each change in one record instead of the `if` checks. A third change then needs one record. |

Parking changes a design approved on 28 December, and the automated checks before a script is shared would no longer run.
The spending ledger must stay, because new scripts written by Claude use it.

## Leave alone

- **The static check of new scripts** (`forbidden()`). It is complicated, but it is a deliberate second barrier next to the sandbox.
- **The three `bwrap` commands.** They look alike but protect different things: the model, a test run and the user's job.
- **The privacy filter and the budget limits.** Simplifying these could leak data or overspend.
- **The word lists in `scope.py`.** They are awkward, but they stop parts of a question from being dropped silently.

## What was checked

- All Python modules were reviewed, and unused code, complexity and imports were also checked with tools (vulture, radon, ruff).
- 219 tests ran without a failure, but **67 were skipped**: 64 need an SNPs_buddy checkout and 3 need bubblewrap.
  The skipped tests cover much of the code above, so run them after any change.
- The thread behind [simplify-user-experience.md](simplify-user-experience.md) reports that with a public SNPs_buddy clone
  at the reviewed revision only 11 tests are skipped and none fail. With the newest `main`, 2 fail and 3
  give errors, because the scripts changed. This review did not repeat those runs.
- That proposal overlaps with changes 4 and 6, so plan them together.
- No real model, GPU, Claude or GitHub call was made. Line savings marked as estimates were not measured.
