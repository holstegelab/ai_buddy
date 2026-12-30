# Design decisions

**Approved on 28 December 2026.** The coding assignments from the original plan are finished. This page keeps the decisions that still apply. See the [working rules](AGENTS.md) for contributors.

Lab members describe a genetic analysis in plain language and receive a command they can check and run. Local Llama helps clarify the question and find an existing script. When the lab needs new code, Llama's confirmed request goes to Claude, and users can try a tested branch while a bioinformatician reviews it.

## Who does what

| Step | Where it happens | What passes on |
|---|---|---|
| Clarify and search | Local Llama or the questionnaire, plus the catalog | A match goes straight to the user. A confirmed gap becomes a short specification. |
| Prepare and authorize | Lab dispatcher | Check privacy and funds. Send only the specification, relevant public code and an invented example. |
| Write code | Claude through the [Messages API](https://platform.claude.com/docs/en/api/messages/create) | A small patch as text. Claude gets no tools, storage or Git access. |
| Review | Lab workspace | Apply the patch on an isolated branch, inspect it independently and run invented examples in a sandbox. |
| Publish and document | Lab coordinator and local Llama | A draft pull request, an email, notes on every decision, then a GitHub review request. |
| Merge | A bioinformatician | Reviewed code in `main`, followed by an updated catalog. |

## Decisions and reasons

- **Users run all analyses in version 1.** The assistant shows commands, including a separate Snakemake dry run. It never touches user data or submits jobs.
- **Biological choices come from the user.** Llama only suggests. The threshold, missing-value rule and denominator are always confirmed, because the invented depths `8, 10, .` give 33.33% or 50.00% depending on one choice.
- **Parts of a question that are not applied are named.** A list of unsupported conditions is never complete, so the assistant compares the question with what each calculation does cover.
- **Recommendations use a pinned revision.** If SNPs_buddy `main` moves, unchanged scripts stay available. Requests and publication wait until the catalog is reviewed again.
- **Claude is used only for missing functionality.** Existing scripts are checked first. Fixed, approved prompts keep questions, paths and data out of the request.
- **One dispatcher and one ledger.** The whole lab shares $100 per UTC month. A request may use $5 automatically and up to $10 with a bioinformatician's approval, including its corrections. A new attempt, branch or month never resets that total. Unknown costs stay reserved until billing confirms them.
- **No automatic retries.** A timed-out call may still be charged.
- **Simulated checks never authorize a release.** Publication needs a passing sandbox run of the exact commit with the pinned tool versions.
- **Agents never approve or merge.** One bioinformatician gets both an email and a GitHub request, tracked separately.

## Before live use

The code is tested offline only. Verify each item on the intended host and keep the related service disabled until it passes.

- Real Llama inference and GPU offload on Spider
- The [rollout check](docs/handoff.md#run-offline-checks) with no skipped tests
- HTTPS access to `api.anthropic.com`, model rates and credits
- A persistent private disk for the ledger, branches and receipts
- GitHub permissions and protection of `main`
- The reviewer's login and email, and the mail service

After the first human merge, update the catalog and confirm that the same question returns the new script without calling Claude.
