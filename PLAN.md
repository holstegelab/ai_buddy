# Local Llama assistant for SNPs_buddy

**Approved on 28 December 2026.** See the [agent rules](AGENTS.md), [10 coding assignments](#coding-assignments) and [rollout checks](#rollout-checks).

Lab members describe a genetic analysis in plain language and receive a command they can check and run. Local Llama clarifies the question and helps find an existing script. When the lab needs new code, users can try a tested branch while a bioinformatician reviews it.

## In scope

- Keep the assistant in `ai_buddy` and reusable analysis scripts in [SNPs_buddy](https://github.com/holstegelab/SNPs_buddy/).
- Reuse the local Llama work in `/project/holstegelab/Share/llama`. Keep model weights, runtime and checkout paths configurable. The [agent rules](AGENTS.md) record the workstation and HPC paths.
- Recommend a matching script and explain what its output means. Ask about missing details that could change the result.
- **Users run all analyses in version 1.** The assistant displays commands for reviewed scripts and provisional branches. It never submits jobs or runs analyses on user data. Agents may test code with synthetic examples in isolation.
- **Use the hosted Claude API only for missing functionality.** Local Llama clarifies requests and looks for reuse. Anthropic runs Claude and returns proposed code. A separate agent reviews that code and its biological assumptions.
- Give one bioinformatician **both a GitHub review request and a separate email**. A documentation agent records how the script works and why each choice was made. A human bioinformatician approves the complete change and merges it into `main`.

## Pilot at the time of approval

The [local pilot](README.md) already supports part of this flow. Extend it in place. The [local setup notes](docs/local.md) describe the existing commands. The [handoff notes](docs/handoff.md) describe an offline simulation.

| Existing component | What still needs work |
|---|---|
| [Catalog](ai_buddy/catalog.yaml) and [snapshot checks](ai_buddy/catalog.py) | Five entries are tied to a specific local Git revision. Only the low-depth workflow has a command builder. Local checks do not prove the remote is current. |
| [Local Llama](ai_buddy/llama.py) and [questionnaire](ai_buddy/__main__.py) | Llama is optional and its suggestions are advisory. The CLI stops at a mismatch. Connect a confirmed gap to the writer while keeping missing information distinct from a missing script. |
| [Budget ledger](ai_buddy/budget.py) and [writer handoff](ai_buddy/handoff.py) | The ledger checks $5 and $10, but its monthly allowance is caller supplied. The writer simulates a Claude Code CLI. Replace that interface with the hosted Messages API and enforce the $100 ceiling. |
| [Private branch](ai_buddy/branch.py) and [synthetic review](ai_buddy/review.py) | The branch accepts changes to one workflow. The reviewer recognizes two inspected fixtures. A simulated result can pass a test. Require real isolated checks for anything offered to a lab member. |

Publication, reviewer notifications and the documentation agent are planned. This review used source and documentation. No live service or HPC run was verified.

## First complete example

“What percentage of samples have low depth at each site?” Ask for the threshold, how to treat missing depth and which samples form the denominator.

Use one row per VCF record, `FORMAT/DP < 10`, no genotype filters and all samples. Missing depth does not count as low. For the invented depths `8, 10, .`, only the first sample counts.

| User's choice | Expected answer | Assistant response |
|---|---|---|
| Divide by all samples | 1 of 3, or 33.33% | Recommend [low_dp_counts.smk at the inspected revision](https://github.com/holstegelab/SNPs_buddy/blob/5994c98a35251e3d7987499c5bf10f7fd31709e8/low_dp_counts.smk). No paid call. |
| Divide by samples with reported depth | 1 of 2, or 50.00% | Ask what to report when all depths are missing. Check for other matching scripts before asking for a change. |
| Denominator unspecified | Both answers are possible | Ask the user which samples to include. Do not select one silently. |

For the first coding exercise, use an explicit choice of `NA` when no depths are reported. Treat it as a pilot example. Other policies require a separate check. Avoid region mode on originals because it forces compression beside the input and uses a fixed temporary filename.

## What users receive

Give the script path, exact revision, review status, assumptions, environment setup and working directory. Show a copyable command with quoted arguments. Clearly mark any values the user must supply. Include a separate dry run for Snakemake, predicted output paths, column meanings and a small check the user can do after running it.

For the pilot, a file named `demo.vcf` in whole-file mode should yield `demo.low_dp_counts.tsv` in the working directory. Recommend a fresh directory because the workflow derives the output name from the text before the first dot. Explain that 33.33% is the expected result for the synthetic site, never a measurement of the user's data.

## Handoff to Claude

The assistant sends a short prompt to Anthropic's [Messages API](https://platform.claude.com/docs/en/api/messages/create) and receives code as text. Claude runs on Anthropic's servers. The lab only needs a small API client for this step.

| Step | Where it happens | What passes to the next step |
|---|---|---|
| Clarify and search | Local Llama and catalog | A matching command goes straight to the user. A confirmed gap becomes a short specification. |
| Prepare and authorize | Lab client | Check privacy and available funds. Send only the sanitized specification, relevant public code and synthetic example. |
| Write code | Anthropic | Return a minimal patch as text. Give Claude no tools, shell, storage access or Git credentials. |
| Review and hand off | Lab workspace | Validate the patch, apply it on an isolated branch, check it independently and run synthetic tests. Share the tested revision as provisional and document it for human review. |

The pilot prompt asks for an optional `denominator=observed` setting and keeps `all` as the default. Include both expected results above and the agreed all-missing policy. The user's VCF and original conversation stay local.

**Separate a missing feature from a new script.** For an edit, identify the pinned file and behavior to preserve. For a new script, agree on the command, output columns, expected results, tool or library and exact new paths. Allow just those files. Refuse an unexpected deletion, overwrite or dependency change.

**Deployment check.** Verify outbound HTTPS from the intended HPC host to `api.anthropic.com` and confirm available API credits. Give only the client access to `ANTHROPIC_API_KEY` through a protected environment. Keep the key out of shared configuration, prompts, Git and test processes. If access is unavailable, keep the sanitized request pending and continue local recommendations.

## Claude API spending policy

**The whole lab shares $100 per month.** Count all users and all paid Claude API tasks against one balance. Block new paid calls if the projected monthly total would exceed $100, even with human approval. Keep local recommendations available and tell the requester when a coding task is waiting for funds.

**Hybrid approval applies to the whole script request, including fixes.** Before each paid call, add recorded spending, outstanding reservations and the proposed reservation including its safety margin. Check the monthly balance separately.

| Projected cumulative cost in USD | Action |
|---|---|
| Up to and including $5 | Allow automatic dispatch within the monthly budget. |
| Above $5 through $10 inclusive | Require a bioinformatician's approval covering the projected total. |
| Above $10 | Block dispatch even with approval. Offer a smaller change or local help. |

For example, after a $4 draft, a $2 correction needs approval because the total reaches $6. A new attempt, branch or month never resets the request total. Spending approval and human review before merging are separate decisions.

### Spending controls

Keep one SQLite ledger on the dispatcher's private, persistent local disk. All users go through that dispatcher. Preserve the existing UTC month convention and reconcile against provider records. Include other charges against the same credits once. With $96 committed, only one of two simultaneous $4 reservations can succeed.

Keep the original request ID through corrections and rebases. The catalog match key includes the base revision, so keep a link to the original billing record if that revision changes. A trusted bioinformatician records the approved amount and request ID privately. A user prompt or model reply cannot grant approval.

Keep the independent reviewer and documentation agent in separate local Llama sessions. Use local tools to test generated scripts on synthetic files. An uncertain review goes to a bioinformatician. Avoid a second paid opinion by default.

1. **Check for reuse locally.** Search reviewed scripts and pending requests before spending. Compare the task, input format, biological rules, expected outputs and base revision. Ignore private paths. Never reuse a result across different denominators.
2. **Prepare a small request.** Send only the missing behavior, essential public source excerpts, conventions, synthetic input and expected output. Limit prompt size locally. Request a minimal patch. Exclude chat history, full repositories, raw logs, lab data and private paths.
3. **Estimate and reserve.** After the privacy check, [count input tokens](https://platform.claude.com/docs/en/build-with-claude/token-counting) for the chosen model. Multiply estimated input tokens and maximum output tokens by their respective [model rates](https://platform.claude.com/docs/en/about-claude/pricing), add the costs and include a safety margin. Use one dispatcher to reserve that amount against both balances in one operation. Require any necessary approval for the request ID and cumulative amount. Queue the task if rates, approval or funds are missing.
4. **Make one generation call.** Use the [Anthropic Python SDK](https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/python) with a timeout and `max_retries=0`. Set the model and `max_tokens` explicitly. Send no tools. Only consider a complete text response with `stop_reason=end_turn`. Reject truncated, empty, malformed or unexpected changes before applying any patch.
5. **Settle the cost even if review fails.** Record the request ID, model, date, returned token usage, calculated cost and outcome without prompt text. Token estimates can differ from billed usage. Reconcile with provider billing and hold the reservation if cost is unknown. A correction requires a fresh budget check under the same request ID. Never retry a paid call automatically.

## Publication and human review

Email the designated bioinformatician when the draft pull request opens. Request their GitHub review when the documentation is ready. Pair their GitHub login and email address in private lab configuration. Record the selection once per request. Keep contact details and credentials out of the public repository.

1. **Prepare a clean branch.** Keep failed drafts private. Create a clean candidate from the reviewed base with only the intended changes. Verify the base, every outgoing commit and the exact code under review. If the base changed, check the match and repeat review before publishing.
2. **Offer provisional use.** After the independent review and real isolated checks pass, publish the branch and open a [draft pull request](https://docs.github.com/en/pull-requests/reference/pull-requests) against `main`. Give the requester a way to fetch the tested commit, commands and limitations. Mark it **provisional, awaiting human review**. Keep it separate from the reviewed catalog.
3. **Send the email.** Include the pull request link, short purpose, tested commit, synthetic test summary, limitations and a note that documentation is underway. Use the lab's approved mail service. A GitHub notification alone does not satisfy this step.
4. **Document and recheck.** A separate local agent writes usage, environment, assumptions, inputs, outputs, checks and limitations on the same branch. Explain each decision with its reason and effect. For example, excluding missing depths changes 33.33% to 50.00%. Reproduce the example and verify the final commit, including the documentation.
5. **Request review on GitHub.** Mark the pull request ready and [request review](https://docs.github.com/en/rest/pulls/review-requests) from the same person. Check existing requests and submitted reviews first. If code changes, invalidate prior checks, revise documentation and flag the superseded commit to the requester.
6. **Leave the merge to a human.** A bioinformatician reviews the code, biological interpretation, tests and documentation. Verify the merge and refresh the pinned catalog before recommending the result by default. A rejected or closed change remains outside the catalog.

**Partial failures.** Track the pull request, selected reviewer and separate email and GitHub outcomes privately. If one channel fails, continue the other when ready. Retry only a confirmed failure. Reconcile uncertain outcomes before repeating anything. Report missing contacts, permissions or delivery evidence to the coordinator. Never infer that a reviewer read a message.

## Coding assignments

Give each task to one coding agent. Tasks 1–3 can proceed together. Tasks 4 and 5 meet at the patch review. Tasks 6–8 deliver the change to the user and reviewer. Tasks 9–10 cover new scripts and verify the full workflow.

Keep related tests with each change. File names refer to the `ai_buddy/` package unless stated otherwise. The agents that later handle lab requests follow [AGENTS.md](AGENTS.md).

### 1. Catalog and command coverage

**No dependencies.** Extend `catalog.yaml`, `catalog.py` and `pilot.py` from the pinned five-script inventory. Preserve the existing low-depth command. Add one verified interface at a time, including required arguments, assumptions, side effects and examples. List unsupported interfaces for manual inspection.

**Check** that stale or missing sources stop matching, a search miss cannot trigger payment and quoted paths survive both the shell and workflow. Keep the two denominator examples distinct.

### 2. Local Llama and conversation

**Start alongside 1.** Own `llama.py` and `__main__.py`. Reuse the isolated worker. Ask for unresolved choices, confirm the requested output and collect the zero-denominator policy when needed. Connect an explicit request for a change to `Gap.confirm` after a successful lookup. Keep the questionnaire available without model weights.

**Check** that malformed Llama output, missing choices and unavailable isolation never launch an analysis or request code. A match displays the command. An agreed mismatch produces a specification without file paths.

### 3. Shared spending controls

**Start alongside 1 and 2.** Own `budget.py` and its tests. Reuse the local ledger. Enforce the $100 monthly maximum even if an operator supplies a higher value. Record the actual model, rates and usage. Keep approval and correction history under the original request.

**Check** $5, $5.01, $10 and $10.01 per request, $100 and $100.01 across users, the $96 concurrency example, duplicate requests, timeouts, reconciliation, month rollover and a changed base. Use fake charges.

### 4. Hosted writer

**After 1–3.** Own `handoff.py`, the API client, `tests/fakes.py` at project root and the handoff tests. Replace the simulated CLI arguments and `total_cost_usd` response with Messages API fixtures. Keep a local-only mode. Validate outgoing data before token counting and generation. Pass the resulting patch and expected parent commit to task 5.

**Check** that a match makes no remote calls. A blocked request makes no paid call. An authorized attempt generates once. Reject incomplete responses, preserve usage for failed patches and never retry automatically.

### 5. Private branches and independent review

**Start with fixtures after 1, then connect 4.** Own `branch.py` and `review.py`. Preserve the isolated Git operations and real sandbox. Require fresh independent inspection of unfamiliar patches. Never allow a simulated pass to authorize publication. Record the exact commit, runner, expected and observed outputs and failures.

**Check** a wrong denominator, all-missing depths, two records at one position, altered input, unsafe paths, skipped checks and changed commits. Verify the outgoing history excludes rejected drafts. A correction after documentation must preserve the notes and require a new check.

### 6. Provisional branch and pull request

**After 5.** Own publication and provisional command generation. Keep network credentials out of the offline Git helper. Use the existing `ai-buddy/` branch prefix and short request ID. Reuse the pull request for that branch. Give the user a command that obtains the tested commit even if it is absent from the shared checkout.

**Check** a changed upstream base, duplicate publication, failed push and stale review. Use a disposable repository and fake GitHub responses. No agent may push to `main`, approve or merge.

### 7. Documentation agent

**After 5, alongside 6.** Own the local documentation prompt and validation. Produce `docs/low_dp_counts.md` on the SNPs_buddy pilot branch. Return the notes and source commit to the publisher, which serializes branch updates. Store reasons and consequences for each biological and implementation choice.

**Check** that the documented example matches the synthetic output and preserves the default. Reject notes based on outdated code. After the notes land, task 5 must verify the final commit.

### 8. Reviewer notifications

**After 6 and 7 agree on events.** Own the private reviewer settings, email sender and GitHub review request. Use the draft and ready events above. Store each outcome against repository, pull request, reviewer and event. Keep delivery state outside the public repository.

**Check** that one fake reviewer gets one email and one GitHub request. Exercise missing settings, a reviewer already requested, timeout after sending, failure of either channel and restart. Replaying a completed event must send nothing.

### 9. Support new scripts

**After 4–7.** Extend the confirmed request, writer, branch checks, synthetic runner and documentation beyond `low_dp_counts.smk`. Keep the pilot working. Begin with a small Python or R command and use Snakemake when steps depend on one another. Keep the allowed paths and checks specific to each task.

**Check** a synthetic request for counts of carriers per alternate allele. With diploid genotypes `0/1`, `1/1`, `1/2` and `./.`, exclude the missing call. Expect three carriers of allele 1 and one of allele 2. A script that reports four copies of allele 1 as four carriers must fail. Confirm the new path was absent at the base and only agreed files changed.

### 10. Integration and rollout

**After 1–9.** Own the end-to-end checks, root `README.md`, `docs/local.md`, `docs/handoff.md` and environment instructions. Replace outdated CLI guidance when the new client lands. Verify the existing pilot first, then repeat with the new script.

**Check** one reuse case, one ambiguity, a blocked budget, a failed review and correction, provisional use, both notifications and a human merge. Use fake external services and synthetic data. Report real sandbox runs separately from simulations. Confirm no step runs an analysis on user files.

## Rollout checks

- **Offline first.** From the project root, run `python -m unittest discover -s tests -t .` in the assistant environment. Record any skipped checks. For the isolated workflow check, see [the sandbox instructions](docs/handoff.md#run-offline-checks).
- **Before live use.** Verify the Llama runtime and isolated synthetic workflow on the intended HPC host. Check the API connection, private ledger, reviewer mapping, mail service, GitHub permissions and protection of `main`. Keep external actions disabled until configured and authorized.
- **After human review.** Confirm the merged revision, record the interface and synthetic example in the catalog, and verify that repeating the same request uses the new script without calling Claude.
