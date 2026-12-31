# Design decisions

**Approved on 28 December 2026.** The coding assignments from the original plan are finished. This page keeps the decisions that still apply. See the [working rules](AGENTS.md) for contributors.

Lab members describe a genetic analysis in plain language and receive a command they can check and run. Local Llama helps clarify the question and find an existing script. When no script fits, a team of separate agents asks, designs, writes and checks a new one without further steps for the user. The team runs on the local model on a GPU node, or on Claude. Sharing a script through SNPs_buddy is done by people, outside ai_buddy.

**Changed on 30 December 2026** at Georgii's request: new scripts are prepared automatically, without approval of each message, by different agents for each job on both models. Later that day: the assistant looks into SNPs_buddy itself, because new scripts appear there from time to time. This replaces the rule that only reviewed scripts are recommended.

**Changed on 30 December 2026** at Hendrikje's request: this repository is only for ai_buddy. It always uses the SNPs_buddy scripts in the folder next to it, so updates are not missed. The list of reviewed scripts with its fixed commit and the pipeline that published changes to SNPs_buddy are removed.

## Who does what

| Step | Where it happens | What passes on |
|---|---|---|
| Clarify and search | Local Llama or the questionnaire, plus every script in the SNPs_buddy folder | A match goes straight to the user. |
| Write a new script | The team below, on local Llama or on Claude through the [Messages API](https://platform.claude.com/docs/en/api/messages/create) | Only a filtered summary and invented examples reach Claude. It gets no tools, storage or Git access. |
| Share a script | A person, in SNPs_buddy | ai_buddy publishes nothing. It finds the script once it is in the folder. |

## New scripts, one agent per job

| Agent | Sees | Must deliver |
|---|---|---|
| Asks | The question (local model only), then the agreed summary (Claude) | No open choice that would change a number |
| Designs | The agreed summary | Rules, settings, columns, and an invented example with its result |
| Checks the biology, before the code | The design without the designer's result | The same result, calculated independently, and a harder example |
| Writes | The design, and evidence from failed checks | One Python file |
| Checks the biology, after the test run | Script, design and produced tables | Serious problems with evidence, limits for the user |
| Checks the code | The same, without the biology findings | Serious problems with evidence |

Code that is not a language model decides whether to continue. It compares the tables, refuses imports and
file operations a script does not need, runs both examples in the sandbox, and enforces the budget.

**Skills.** Each role also gets [short skill texts](docs/setup.md#skills), the same on both models. On 30 December
2026 Georgii asked for real skills from [mattpocock/skills](https://github.com/mattpocock/skills) and
[pstack](https://github.com/PickleBoxer/pstack). Both have an MIT licence. The texts in `ai_buddy/skills/` are shortened but
not reworded, and each names its source commit. Only skills that help one of these roles are included, because every text
uses the smaller context of the local model. Their other ideas in this design are a log of every step and trust in a
real run over a report.

**FAIR.** Also asked for on 30 December 2026. New scripts and their tables are described so that a colleague can find,
understand and reuse them. A program checks what needs no judgement, and `record.py` writes the metadata, so a model
cannot invent a checksum or version. [What is checked and what is guidance](docs/setup.md#fair-checks).
Accessible never means public. The shareable file has no paths, and neither file goes to Claude.

## Decisions and reasons

- **Users run all analyses in version 1.** The assistant shows one command to paste. Its own code reads only VCF headers and sample lists. It never changes user data or submits jobs.
- **Biological choices come from the user.** Llama only suggests. The threshold, missing-value rule and denominator are always confirmed, because the invented depths `8, 10, .` give 33.33% or 50.00% depending on one choice.
- **Parts of a question that are not applied are named.** A list of unsupported conditions is never complete, so the assistant compares the question with what each calculation does cover.
- **Every script in the SNPs_buddy folder can be used.** The folder is read again for each question, so nobody registers a script. The search for a new script starts only after this one finds nothing or the user declines.
- **Options come from the code, not from a model.** `library.py` reads them without running the script. The model may pick a script from the list and point to values that stand in the question. Any other script name, option or value is dropped, required settings are asked, and the user sees all settings before the command.
- **The label never blocks.** A command that was read automatically ends with `NOT REVIEWED`. So does a guided question, because no version is fixed. Low depth and cohort frequencies have guided questions while their script has the settings that these fill in. Otherwise it is read like any other.
- **GitHub may be ahead of the folder.** The assistant compares commit numbers with public `main` and prints the `git pull` command. It never updates the folder. Without a connection it stays silent.
- **The tests check what the guided questions assume.** They run on the current scripts, for example whether a missing depth is ignored. A failing test means that SNPs_buddy changed and `pilot.py` needs a look.
- **Claude is used only for missing functionality.** Existing scripts are checked first. The question stays with the local model, and a filter cleans its summary before Claude receives it. The filter is a safeguard, not a guarantee, so the exact text is shown for ten seconds before it goes.
- **Hosted calls require the API key and a verified shared budget.** `--writer local` keeps everything on Spider.
- **New scripts belong to the person who asked.** They stay in a private folder, are marked as not reviewed, and are never published or merged by themselves. Their job runs with a read-only view of all other files and without network.
- **A bigger local model on GPU nodes.** Qwen3.8-27B fits one 40 GB A100. Llama 3.3 70B needs two. A larger model is only worth it if it writes scripts that pass more often, so compare them on the same questions.
- **Private histories and a shared budget.** Each user has a $20 default. The whole lab shares at most $100 per UTC month.
  Paid calls reserve funds in both ledgers together. A missing shared balance disables hosted calls.
  Keep a workspace spending limit in the Claude Console as a second check. A request may use $5 automatically and up to $10 with a bioinformatician's approval, including its corrections. A new attempt, branch or month never resets that total. Unknown costs stay reserved until billing confirms them.
- **No automatic retries.** A timed-out call may still be charged.
- **A script is offered only on a clear match.** Two words of its name or title have to be in the question. One common word, such as "variant", gives a list of the closest scripts and no proposal.
- **A named script gets the same checks.** Choosing one of the two guided scripts with `--script` runs the checks of its guided question, and a batch command stops with code 3 on a condition that the script does not apply.
- **A result never replaces a file.** A result with the path or name of an input, or of a file that is already there, is refused.
- **Carriers have no guided question.** SNPs_buddy has no script for it. A question about carriers says so and offers the agreed definition as the start of a new script.
- **Money questions have a command.** `ai_buddy costs` shows the spending, records a charge from the Claude Console and records an approval. `ai_buddy check` says whether the guided questions still fit the folder.
- **Agents never publish, approve or merge.**

## Before live use

The code is tested offline only, with invented replies in place of both models. Verify each item on the intended host and keep the related service disabled until it passes.

- Real Llama inference and GPU offload on Spider
- New scripts from both teams on a few questions with known answers, checked by a bioinformatician
- The spending limit on the Claude Console workspace
- The [offline tests](docs/setup.md#offline-tests) with no skipped tests
- HTTPS access to `api.anthropic.com`, model rates and credits
- Persistent storage with verified SQLite locking for both ledgers
