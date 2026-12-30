# Handoff and offline checks

The `ask` command prepares recommendations and can
[save an agreed change locally](local.md#save-a-change-request).
It never spends credits. These maintainer checks use invented examples
and fake billing data. They establish no live balance, service access
or reviewer availability. A bioinformatician owns the merge.

## 4a. Spending and duplicate requests

Use [`Gap.confirm` and `Ledger`](../ai_buddy/budget.py) after a successful
catalog lookup and explicit confirmation of a missing behavior. Reuse
the reviewed workflow for the 33.33% definition. For the 50.00% definition,
first agree on the result when all depths are missing. `NA` marks the
percentage as undefined, `skip` omits the row and `zero` reports zero.
These choices affect interpretation and create distinct requests. Only
the `NA` policy is eligible for the current writer.

The **match key** covers the reviewed base revision, input format,
biological rules and output definition. A rebase changes this key.
The **billing request ID** stays tied to the original specification
across rebases, corrections and UTC months. A different denominator
or all-missing policy gets a different ID. File paths, branches and
attempt numbers have no bearing on the match.

### Shared balance and approvals

Route everyone through one dispatcher. Keep one SQLite ledger on its
private, persistent local disk in a directory with mode `0700`. Use
`Decimal` USD with at most six fractional digits. The ledger stores
integer millionths of a dollar.

The whole lab shares **at most $100 per UTC month**. A trusted operator
sets the verified allowance and other charges with
`set_month("YYYY-MM", allowance=..., other=...)`. Exclude calls already
in the ledger from `other`. Both new and previously stored allowances
are capped at $100. With $96 committed, only one of two simultaneous
$4 reservations can succeed. An unknown balance blocks dispatch.

Before each call, add previous charges, outstanding reservations and
the proposed cost including a positive safety margin. Check this
request total separately from the monthly balance.

| Projected request total | Required action within the monthly budget |
|---|---|
| Up to $5.00 | No additional spending approval required. |
| Above $5.00 through $10.00 | A bioinformatician must approve at least this cumulative total for the request. |
| Above $10.00 | Block the call, even with approval. |

For example, a confirmed $4 bill plus a $1.80 correction and a $0.20
margin needs approval for $6. If the first call still holds $5 and its
$4 cost is only an estimate, the same correction needs approval for $7.
Approval to spend never authorizes a merge.

Use `ledger.identify(gap)` to get the billing ID. After verifying the
bioinformatician's approval privately, a trusted operator records
`ledger.record_approval(request_id, Decimal("6"))` for this example.
The ledger keeps the timestamp and amount. Recording zero revokes the
approval. Neither a prompt nor a model reply can authorize spending.
The ledger does not authenticate the operator or contact billing.

### Upgrading an existing pilot ledger

Stop the old dispatcher and preserve a private backup. Opening the
same database with `Ledger(path)` adds the missing columns and tables
while retaining previous calls, balances and pending reservations.
Earlier records used a hash without storing the biological definition.

For each historical request with calls, recover its **original** choices
and reviewed revision. Recreate that `Gap` and check its `key` against
the stored request ID before calling `ledger.identify(gap)`. Identify
all such requests before resuming spending. If records are missing
or conflicting, keep requests local and resolve them against private
records. A `migration_required` decision blocks further dispatch.
For example, if two previous base revisions carried charges for the
same biological request, `identify` cannot combine both histories.
Dispatch stays blocked until a trusted operator resolves the records.
Starting a fresh database would lose spending and duplicate checks.

### Reserving and settling a call

1. Run `preflight` before counting tokens. Only `estimate` continues.
   A correction must name the latest completed call ID in `correction_of`.
   A repeat request without this link is a duplicate.
2. Supply verified `Rates` for the exact model in USD per million input
   and output tokens. `reserve` prices the estimated input and maximum
   output, adds the margin, and checks reuse and both limits in one
   transaction. Only `reserved` returns a new call ID. Use a flat cap
   only for offline accounting tests.
3. Call `finish` even for invalid patches. Record the outcome, returned
   model and usage. Until final billing, both balances count the greater
   of the full reservation and the estimated cost. Timeouts, missing
   or zero token counts, unexpected models and unpriced cache fees
   block corrections pending reconciliation.
4. If a worker crashes, confirm it has stopped before calling
   `finish(call_id, outcome="interrupted")`. Pending calls cannot be
   reconciled. Never retry automatically.
5. Use `reconcile` once with the provider's final charge, including a
   confirmed zero or overshoot. Only then can unused funds be released.
   [Check a hold or overage](billing.md) with `history(request_id)`.

## 4b. Prepare one Messages API request

The [handoff](../ai_buddy/handoff.py) supports an edit to
`low_dp_counts.smk` and a [new carrier script](#9-check-a-new-carrier-count-script).
For the edit, the proposed `denominator=observed` setting divides
by the number of reported depths on each record and returns `NA` for a
zero denominator. It keeps `all` as the default and rejects unknown
denominators or `observed` in region mode.

### Open a pending request locally

The [requester's saved file](local.md#save-a-change-request) may be on
another host or owned by a different account. Receive only the unchanged
`<key>.json` and full match `key` via the approved private channel.
Store the regular file with mode `0600` in the dispatcher's private inbox
(`0700`). Avoid symlinks. The [queue](../ai_buddy/queue.py) checks the
same permissions and contents on duplicate saves and intake. Keep
existing records intact. The key alone cannot retrieve a file. Keep the
inbox, ledger and private branches on persistent storage.

Use `Path` objects for the reviewed checkout (`repo`) and `private_inbox`.
These calls use the dispatcher's shared `ledger` and stay offline.

```python
from ai_buddy.handoff import dispatch, pending_branch

branch = pending_branch(repo, ledger, key, directory=private_inbox)
draft = dispatch(repo, branch, ledger)
print(draft.status, draft.reason)
```

`pending_branch` checks the canonical JSON against the current catalog
and retains a copy under `pending` beside the ledger. Confirm intake to
the requester only after this succeeds. After a restart, reopen the same
branch with `pending_branch(repo, ledger, key)` using the retained copy.
On first use, [`Branch.create`](../ai_buddy/branch.py) copies the reviewed commit,
trees and blobs into a private bare repository. The branch name starts
with `ai-buddy/` and the first 20 characters of the billing request ID.
No earlier history, unrelated branches or credentials are copied.
The shared checkout stays untouched.

For a supported base, `dispatch` without a client returns `local_only`
without reserving money. An `unsupported_base` result keeps the request
local. Read `draft.reason` and recheck the [supported source and
environment](../ai_buddy/base.py) before proceeding. The dispatcher
checks the base before remote token counting and again before reserving
funds. The reviewer repeats the check independently. Queued records may
remain after a call. Check the ledger for prior attempts before acting.

### Hosted generation

Only the authorized dispatcher needs the optional
[writer environment](../environment-writer.yml). It pins Python 3.11
because the selected HTTP client requires Python 3.11 or newer.
To prepare it on the approved host, use

```bash
conda env create -f environment-writer.yml
conda activate ai_buddy_writer
```

Only in this optional environment, run the
[offline SDK check](../tests/check_writer_sdk.py) from the project root
with the reviewed sibling checkout present.

```bash
python -m unittest tests.check_writer_sdk
```

This separate check uses the installed `anthropic==2.14.0` and
`httpx2==2.16.2`, an invented key and in-memory HTTP responses.
It blocks DNS and outbound connections. All three checks passed
separately from the main suite. They verified a successful token count,
generation and usage record, refusal of a redirect and no automatic
retry after a server error.

Verify outbound HTTPS to `api.anthropic.com`, the chosen model,
rates, credits and shared ledger before enabling external requests.
Supply `ANTHROPIC_API_KEY` only in the client's protected environment.
Keep credentials out of tests, worker processes, prompts and Git.

1. [`hosted_client()`](../ai_buddy/client.py) yields `None` by default.
   The operator must explicitly authorize the client with
   `authorized=True`. A missing key, unavailable SDK or nonempty
   `ANTHROPIC_CUSTOM_HEADERS` leaves the request local. The adapter
   ignores environment proxy settings, disables redirects, sets a
   60-second timeout and uses `max_retries=0`.
2. With a client, supply `dispatch` with verified `rates`, an explicit
   `max_tokens` between 1 and 8,192, and a positive `Decimal` margin.
   The dispatcher checks the reviewed source and the ledger before
   counting tokens. Token counting itself sends text to Anthropic.
   Both outgoing messages must match an approved digest. The prompt
   contains fixed instructions, any needed public excerpts and invented examples
   in at most 2,048 ASCII bytes. No chat, private paths or tools are sent.
3. After counting, the dispatcher checks the source and branch tip
   again. Only a successful reservation permits one
   [Messages API](https://platform.claude.com/docs/en/api/messages/create)
   generation call. Missing rates or approval, insufficient funds,
   an unavailable counter or a changed revision block generation.
4. The response must use the requested model and contain complete usage
   with positive input and output token counts, one nonempty text block
   and `stop_reason=end_turn`. The patch must
   be a single ASCII diff of at most 8,192 bytes changing only the
   intended file. An edit must preserve the existing file path. A new
   script must use its agreed, previously absent path. A stale parent
   blocks the commit. Even a rejected
   response may incur a charge.
5. A `received` result identifies a private commit awaiting independent
   review. Keep failed attempts private. Investigate before requesting
   a correction.

### Request one correction

Confirm the cause locally and choose one approved reason. Never send
raw logs or free-form review text. If none fits, keep the request local.

| Reason | When to use it |
|---|---|
| `patch_format` | Either task returned a malformed diff. |
| `diagnostic` | Either task failed to identify the invalid field or option on rejection. |
| `depth_counts` | The workflow miscounts low depths or mishandles an empty observed denominator. |
| `carrier_counts` | The carrier script miscounts distinct samples per ALT or mishandles incomplete calls. |
| `overwrite` | The carrier script fails to preserve an existing output. |

Preview the fixed prompt locally with
`prepare(repo, branch.gap, correction="diagnostic")` from
[`ai_buddy.handoff`](../ai_buddy/handoff.py). For a separately authorized
attempt, add `correction_of=last_call_id, correction_reason="diagnostic"`
to the usual `dispatch` call. Use the latest completed call ID and the
same reason as the preview. An absent, unknown or inapplicable reason
on an otherwise eligible correction returns `correction_reason_required`
before token counting. Each correction needs a new reservation under the
original billing ID and supplies a replacement diff against the original
base. Repeat independent review. Never retry automatically.

## 5. Inspect and check a candidate

The [reviewer](../ai_buddy/review.py) checks the pinned workflow and
environment, changed paths, file modes and outgoing history before
running code. The history must contain one clean code change and at
most one documentation commit. Rejected drafts remain private.

Two known workflow fixtures have already been inspected for safe
execution. One deliberately uses the wrong denominator. For unfamiliar
code, first read the entire change and check paths, dependencies,
resource costs and input preservation. A trusted operator who has
checked that exact commit and SHA-256 digest supplies
`Inspection(commit, digest)`. Pass it to `review` as `inspection=`,
alongside the paths to `model=` and `llama_runtime=`. A fresh local
Llama session checks the workflow and diff and derives both expected
tables. An uncertain review or disagreement blocks execution and
needs a bioinformatician's attention.

Both `review` and `inspect_change` default to `llama_threads=4`,
`llama_timeout=120` seconds and `gpu_layers=0` for CPU inference.
For a [GPU allocation](local.md#gpu-session), supply the CUDA prefix
as `llama_runtime` and use `gpu_layers=-1` for all layers. In `review`,
`runtime` selects the [analysis environment](runtime.md) for synthetic
tests. Use a dedicated conda prefix with the required tool versions.
System tools can exercise the examples locally, but even a passing
system run has `runtime_matches=False` and cannot authorize publication.

For every depth workflow, the isolated runner also checks that
`denominator=all` gives the default answer. A dry run with an unknown
denominator or `observed` in region mode must fail with a relevant
diagnostic. An unrelated failure cannot satisfy these checks.

These are the expected values for the four records in the synthetic VCF.

| Site | Sample depths | Count below 10 | Default `all` | Proposed `observed` |
|---|---|---:|---:|---:|
| chr1:101 | `8, 10, .` | 1 | 33.33% | 50.00% |
| chr1:102 | `., ., .` | 0 | 0.00% | NA |
| chr1:103 | `0, 9, 14` | 2 | 66.67% | 66.67% |
| chr1:103 | `., 4, .` | 1 | 33.33% | 100.00% |

The first record at position 103 is multiallelic. An uncalled genotype
there has depth 0 and still counts as low. Both records at position 103
must remain separate. The second catches a denominator reused from the
previous row.

Each `review-*.json` beside the private repository records the request,
exact commit, workflow digest, runner, tool versions, resource limits,
expected and observed tables, errors and pass status. A mismatch, a
skipped check or a branch change blocks the result. A simulation always
gives `passed=False`. The JSON
is audit history only. After a restart, repeat the real isolated checks.
Use `report.require_current(branch, publication=True)` before publishing.
A correction preserves existing notes but marks them stale. Review the
new code, update the notes and verify the final commit again.

## 6. Publish the tested branch

Follow the [provisional release guide](publication.md) to verify the
upstream base, publish only the checked history and share the tested
commit. Keep the private publication receipt for the notification checks.

## 7. Document and recheck the workflow

After the draft opens, use the same private `branch` and its current
passing `report`. The [documentation agent](../ai_buddy/documentation.py)
starts a separate local Llama session. Supply the GGUF file and Llama
conda prefix as `Path` objects. These calls stay local.

```python
from ai_buddy.documentation import draft_notes
from ai_buddy.publication import attach_notes
from ai_buddy.review import review

notes = draft_notes(
    branch, report, model=model, runtime=llama_runtime,
    threads=4, timeout=120, gpu_layers=0,
)
final_commit = attach_notes(branch, report, notes)
```

Here `runtime` is the Llama prefix. The example uses the CPU defaults.
For GPU inference use the CUDA prefix and `gpu_layers=-1`. Set `threads`
within the CPU allocation and allow enough seconds in `timeout` for
model loading and generation.

For depth, the agent checks the default, all-missing policy and both
synthetic tables. For carriers, it checks the full TSV including its
header. It orders the approved decisions in `decision_ids` (`D1`–`D9`
for depth or `C1`–`C6` for carriers). Each must occur exactly once.
Missing, duplicate or unknown IDs, a nonempty `unresolved_ids` list or
a changed example block the notes. Resolve uncertainty with a
bioinformatician. The local renderer supplies the explanations, commands
and invented VCF. Excluding missing depths changes the denominator for
`8, 10, .` from three to two. The count stays one and the percentage
changes from 33.33% to 50.00%.

`attach_notes` checks the source commit under the branch lock and
writes `docs/low_dp_counts.md` or `docs/carrier_counts.md` on that branch.
If the branch changed, review the new tip and prepare fresh notes.
The old report cannot authorize the new commit.

Repeat [step 5](#5-inspect-and-check-a-candidate) for `final_commit`.
For an unfamiliar workflow, get a fresh trusted inspection bound to
that commit and supply both local reviewer paths again. For an
inspected fixture, supply the dedicated analysis prefix as a `Path`.

```python
final_report = review(branch, runtime=prefix)
final_report.require_current(branch, publication=True)
```

The final review checks the complete notes against the workflow digest
and repeats the isolated dry runs and synthetic examples. Give the
publisher the new report to update the same pull request. Only the
verified, documented revision can proceed to the GitHub review request.

## 8. Notify the human reviewer

The [notification journal](../ai_buddy/notifications.py) lives on the
coordinator's private local disk, outside the public repository. Use
`Notifications(path)` with a regular file in a directory with permissions
`0700`. Keep the same database across restarts. It stores one reviewer
pair per billing request and pull request plus a history of delivery
states, revisions and times. It excludes message bodies, raw errors
and service credentials.

1. Configure `AI_BUDDY_REVIEWER_LOGIN` and `AI_BUDDY_REVIEWER_EMAIL`
   privately for one designated bioinformatician. Pin the pair once
   with `journal.select(pub, Reviewer.from_env())`, where `pub` is the
   verified publication. An incomplete pair gives `missing_reviewer`
   on first use. A conflicting selection requires manual investigation.
2. On the draft event, use `journal.draft(pub, github, mailer)`. The
   email includes the pull request link, purpose, tested commit,
   synthetic checks, limitations and documentation status.
3. After the final documented commit passes review and is published,
   use `journal.ready(pub, github)` with the updated publication.
   The coordinator checks the current receipt and live pull request
   before each action, marks the pull request ready and checks
   existing requests and submitted reviews before asking
   the same person to review it. Failure of either channel leaves the
   other available.

Only an authorized sender should use
`SMTPMailer.from_env(authorized=True)`. Configure the approved SMTP
service with `AI_BUDDY_SMTP_HOST`, `AI_BUDDY_SMTP_FROM`,
`AI_BUDDY_SMTP_USER` and `AI_BUDDY_SMTP_PASSWORD` in that protected
process. The connection uses TLS from the start with a 30-second
timeout. `AI_BUDDY_SMTP_PORT` defaults to 465. With no authorization
or incomplete settings, the factory returns `None`.

Inspect the result of each action. Check the stored delivery state
with `journal.status(pub, event)` for `email` and `github` separately.
Replaying a completed action returns the historical delivery outcome.
Use `journal.live_status(pub, github)` for a read-only check of the
current publication and designated reviewer. If it returns `absent`,
investigate the difference before taking action. An absent request
does not authorize resending.

| Result | Coordinator action |
|---|---|
| `accepted`, `requested`, `reviewed` | Keep the record. Replaying a completed event sends nothing. Mail acceptance gives no evidence that a person read it. |
| `unconfigured`, `missing_reviewer`, `unavailable` | Check private settings, permissions and service availability. |
| `stale`, `not_ready` | Verify the current branch, base, documentation and check results. |
| `superseded` | A new commit needs its own review check. Call `ready` with the verified, documented revision. An outstanding request still counts, but a submitted review only covers its commit. |
| `failed` | Resolve the confirmed failure. Only an explicit `retry=True` allows another send. |
| `uncertain` | Stop and reconcile. An interruption can happen after the service accepted the action. |

On restart, check the [latest private receipt](publication.md#follow-up-after-a-revision-changes)
and current GitHub status. For an unresolved outcome, stop any active
sender and verify the service's records. Only a trusted operator with
evidence should call `journal.reconcile(pub, event, accepted=True)` or
`accepted=False`. Without evidence, leave the event uncertain.

## 9. Check a new carrier count script

The [carrier request](local.md#carrier-counts) follows the same private
queue, spending, review and publication steps. The
[agreed interface](../ai_buddy/carriers.py) covers one new Python
script. Check the reviewed base before dispatch. If the script already
exists, verify its interface and assumptions before recommending it.
Do not overwrite it with a new-file patch.

The writer may add only `carrier_counts.py`. The separate documentation
step adds `docs/carrier_counts.md` on the same branch. As in
[step 7](#7-document-and-recheck-the-workflow), use `draft_notes`
and `attach_notes` and review the new commit. The carrier template
checks the complete synthetic table, the decision explanations and
the script digest. The command below is the proposed interface for the
invented VCF. Use it only with the tested commit and its environment.

```bash
python -I -B carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv
```

The script should use Python 3.11 and stream a plain multi-sample VCF
through `bcftools query`. The VCF header must declare `FORMAT/GT`.
No new dependencies are needed. Check that the output begins with
the tab-separated header `CHROM POS REF ALT carriers`.
Keep 1-based positions and preserve record order and ALT order.

| Synthetic input | Expected result and reason |
|---|---|
| `chr1` 101, REF `A`, ALT `C,G`, GTs `0/1 1/1 1/2 ./.` | Three carriers of C, one of G. Four copies of C include two in the same individual. Reporting four carriers fails the check. |
| `chr1` 102, REF `T`, ALT `C`, GTs `1\|0 0/. ./1 0/0` | One carrier of C. The phased call counts and the partial calls are excluded. |
| Another record at `chr1` 102, REF `T`, ALT `G`, all GTs missing | Keep this record separate. Zero carriers of G. |
| `chr1` 103, REF `C`, ALT `A,G`, GTs `2\|2 2\|1 0/0 0/2` | One carrier of A and three of G. Phase and the order of the two alleles do not affect the count. |
| A record without ALT | No output row. |
| A header-only VCF | The output contains just the header. |
| A header without a GT declaration | Reject the input. All-missing calls and a missing field definition have different meanings. |
| A complete GT that is non-diploid or uses an allele index outside the record's REF and ALT list | Report the error and leave no partial output. |

Use the [invented inputs and expected tables](../ai_buddy/carrier_checks.py)
in an isolated workspace. Check input preservation and refusal to
overwrite an existing table. Only a human can merge the reviewed change.
Verify the merged source and update the catalog before offering this
command by default.

## 10. Check the handoff before rollout

Start with the [offline checks](#run-offline-checks) and review any
skipped cases. Use invented data, disposable repositories and fake
services. Keep external actions disabled during these checks.

| Check | What to verify |
|---|---|
| Reuse and clarification | An exact match shows the reviewed command. An unresolved denominator asks for a choice. Neither can queue a paid attempt. |
| Conflicting requests | Try cases-only carriers and a PASS requirement for cohort AF. Each should prompt for clarification and leave the queue unchanged. |
| Cohort statistics | Check valid multiallelic calls separately from the [known genotype and Fisher limitations](local.md#cohort-allele-frequencies). |
| Historical coverage | Confirm the original gap fixtures ran. Test installed depth and carrier changes individually and together before promoting the catalog. |
| Spending | Unknown funds, insufficient balances and missing approval leave the request pending. Local recommendations still work. |
| Correction | A wrong denominator or a carrier count based on copies fails independent review. A [confirmed correction](#request-one-correction) keeps its original billing ID. An unknown cause stays local. |
| Runtime | Check the tool versions, failure diagnostics and resource limits in the [isolated rehearsal](runtime.md). An out-of-policy run must block publication. |
| Provisional handoff | The requester can obtain the exact tested commit without changing the shared checkout. The coordinator flags any superseded revision. |
| Human review | One draft email and one GitHub request for the documented change target the same reviewer. An uncertain delivery stays on hold until reconciled. |
| After a human merge | Check the merged revision and file contents, refresh the reviewed catalog and repeat the same question. A verified match should return a command without contacting the writer. |

Before live use, repeat the [worker check](local.md#optional-linux-worker-check)
and isolated rehearsal on the intended Spider compute node. Verify real
inference with invented inputs and check the layer count for GPU sessions.
Save a synthetic request on persistent storage, confirm dispatcher intake
and reopen it after the allocation ends. If isolation or persistence
fails, keep publication disabled.

Confirm the
[writer connection and billing setup](#hosted-generation), persistent
private storage, [GitHub permissions and branch protection](publication.md#for-the-coordinator),
and [reviewer mapping and mail configuration](#8-notify-the-human-reviewer).
Keep any unverified service disabled. Never use a real research file
to test the handoff.

### Operator handoff

The `ask` command stops at local preparation. Each stage below is a
separate operator call. Run the external stages only with configured,
authorized clients. Keep the queue, ledger, private branch, publication
receipts and notification journal outside the public checkout.

1. Use [`pending_branch`](#open-a-pending-request-locally) to load
   the full match key against the reviewed base. Use the same ledger
   for all users. Check the earlier calls and approvals before dispatch.
2. Use [`dispatch`](#hosted-generation) with the approved client,
   model rates, token limit and safety margin. Continue only on
   `received`. A timeout or rejected patch requires investigation.
3. Use [`review`](#5-inspect-and-check-a-candidate) with the dedicated
   analysis prefix. After `report.require_current(branch, publication=True)`
   succeeds, call `publisher.publish` and
   `publisher.instructions` for the
   [provisional revision](publication.md#for-the-coordinator).
4. Pin the [reviewer pair](#8-notify-the-human-reviewer) with
   `journal.select`. Use `journal.draft` for email. Track its
   result independently while the documentation proceeds.
5. Run [`draft_notes` and `attach_notes`](#7-document-and-recheck-the-workflow).
   Review the final commit again. Republish to the same pull request,
   tell the requester which commit supersedes the earlier one and
   call `journal.ready` for GitHub review. Leave approval and merging
   to a human.

### Verify a human merge

Use the final documented publication, its passing report and the same
private reviewer record. Verify the merged `main` in a separate local
checkout with enough Git history to reach the original reviewed base.
After a coordinator restart, repeat `review(branch)` with the required
inspection and runtime options. A saved JSON log cannot replace a
passing report. Keep the original reviewed catalog for the base
comparison. Supply an unused `Path` for the new YAML file.

```python
from ai_buddy.rollout import refresh_catalog

refresh_catalog(
    repo, branch, final_report, final_publication,
    publisher=publisher, notifications=journal, destination=destination,
)
```

The [verification step](../ai_buddy/rollout.py) reads GitHub and
requires a protected `main`, the designated person's approval of the
tested revision no later than the merge time and evidence of a human merge.
The approval must still be valid. A dismissal or later request for
changes blocks the update. The merge must be the current tip of both
remote and local `main`, descend from the previous pin and have the
same tree as the reviewed branch. A conflict resolution or unrelated
edit requires a fresh check.

The function writes a new file only. It defaults to checking the
bundled pin. Pass `current=previous_catalog` when the reviewed base
uses a different trusted YAML file. If the evidence is missing, keep
the previous catalog. Never replace the shipped pin with the output
of a rehearsal.

For each new capability, `refresh_catalog` validates the complete notes
against the tested script and stores `reviewed_notes` in its catalog
entry. This records the contract version, source SHA-256 and Git blob
ID of the notes. Later lookups check all three, so editing the template
for future notes leaves older verified examples usable. The original
pilot needs no such entry. For an older staged depth or carrier extension
without this record, repeat the verified promotion into a fresh file.
Do not fill in the fields by hand.

Inspect the staged catalog using [the local lookup](local.md#1-check-the-reviewed-snapshot).
Confirm the listing shows the new commit, supported interface and
synthetic expectation. Repeat the original request against the merged
checkout and check the command, output and assumptions. An exact
match must return exit code 0 without creating another coding request.
The maintainer decides when to install the verified snapshot.

### Carry a staged pin into the next request

The [integration rehearsal](../tests/test_integration.py) tries both
orders, depth first and carriers first. After each simulated merge it
installs the snapshot as the default in a disposable copy, starts a new
CLI and checks which requests have a reviewed command. The first
verified snapshot becomes the base for the second change.

Keep the same billing ledger across both requests. For a trusted staged
file `snapshot`, use
`--catalog "$snapshot"` for local lookup and question handling.
Pass the same file as a `Path` via `catalog_path=snapshot` to
`pending_branch`, `dispatch`, `prepare` if called separately, and
`Publisher(directory, github, catalog_path=snapshot)`.
For the next merge, use `refresh_catalog(..., current=snapshot)`
and a different, unused destination. Omitting these options uses
the bundled catalog.

## Run offline checks

From the project directory with `ai_buddy` active, use a sibling
`../SNPs_buddy` checkout matching the installed catalog. Its history
must also contain the [original pilot revision](../tests/fixtures/pilot.yaml)
and its files. Historical handoff checks read that snapshot into
disposable repositories. They use a fake Messages client and need no
account or API key. Keep the shared checkout untouched.

If the sibling checkout is missing, tests that depend on it skip. Use
`python -m unittest discover -v -s tests -t .` to see which cases ran.
Record missing coverage separately from intentionally disabled sandbox
checks. A skipped case cannot verify rollout.

Run the default unit checks from the project root.

```bash
python -m unittest discover -s tests -t .
```

For a narrower check, choose the relevant modules.

```bash
python -m unittest tests.test_budget tests.test_handoff
python -m unittest tests.test_branch tests.test_review tests.test_documentation
python -m unittest tests.test_github tests.test_publication tests.test_notifications
python -m unittest tests.test_carriers tests.test_integration
```

**Before rollout, run the full rehearsal with no skips.** Use Linux
and check the [sandbox requirements and resource limits](runtime.md)
first. Replace the example path with the dedicated analysis conda prefix.
Keep the assistant environment active to launch the tests.

```bash
AI_BUDDY_SANDBOX_TEST=1 AI_BUDDY_TEST_RUNTIME="/example/envs/snp_buddies_env" \
  python -m tests.check_rollout
```

The [rollout check](../tests/check_rollout.py) requires both environment
variables, the installed and historical Git objects and all discovered
tests to pass. Exit code 2 means the sibling checkout or required
settings were missing. Exit code 1 means the run failed, skipped a
check or found no tests. Only exit code 0 passes this rehearsal.
The [Llama worker check](local.md#optional-linux-worker-check) and
[writer SDK check](#hosted-generation) run separately.

### Status of review findings

Numbers refer to the [original pilot review](../ai_buddy/SUGGESTIONS.md).

| Finding | Current behavior and remaining checks |
|---|---|
| 1 | [Recognized conflicts](local.md#3-match-the-question) stop with exit code 3 before a command or queue entry. Confirm the calculation yourself. |
| 2 | **Upstream cohort code is unchanged.** [Validate allele indices and recompute extreme Fisher p-values](local.md#cohort-allele-frequencies) independently. Even TSV-only runs retain plot points in memory for every cohort pair. |
| 3, 10 | [Isolated checks](runtime.md) require specific rejection messages. Publication requires matching tool versions. Review resource limits before running. |
| 4, 5, 9 | The dispatcher checks the [supported base](#open-a-pending-request-locally) before counting tokens. [Reservations](billing.md) remain committed until billing is confirmed. Each [correction](#request-one-correction) needs a confirmed reason. |
| 6, 7 | [Promoted catalogs](#verify-a-human-merge) bind notes to reviewed code. The [rollout rehearsal](#run-offline-checks) checks both installation orders and fails on skips. |
| 8 | [Local saving](local.md#save-a-change-request) and [dispatcher intake](#open-a-pending-request-locally) check file permissions. Confirm the dispatcher retained a copy. |
| 11 | [Check the receipt and live review status](publication.md#follow-up-after-a-revision-changes). Tell requesters about every known superseded commit. |

### Workstation verification

**All 148 tests passed with no skips** in the strict bubblewrap
rehearsal on the shared mount and in a local copy. Python 3.12.3
launched the tests. The
temporary analysis prefix contained Python 3.11.8, bcftools 1.17,
HTSlib 1.17, Snakemake 7.32.4 and PuLP 2.7.0.

On the shared mount, default discovery with Python 3.10.13 passed
140 tests and skipped eight. With the sibling checkout absent, 48 of
148 tests skipped and the strict rehearsal returned 2. All three SDK
checks passed on Python 3.11.8 using temporary pinned packages and mock
HTTP responses. The separate Linux worker check passed with a fake model.

An interactive CLI check used the shared catalog and a stand-in model
in each CPU and GPU session. Three questions reused one worker. The
first produced 33.33%, the follow-up gave 50.00% for reported depths,
and after `/new` an inclusive cutoff triggered clarification. The
timings reported three lookups and three replies per session. The GPU
device mounts and offload counts were simulated.

The tests used synthetic files, disposable Git repositories and
simulated model replies, charges, GitHub responses, mail and human review
events. The full upstream conda environment, Spider runtime, real Llama
inference and live services still need separate verification.

Three warm lookups of the same bundled pin on the shared mount took
1.622, 1.572 and 1.565 seconds before batching Git reads and reusing
the file list. Afterward they took 1.355, 1.299 and 1.372 seconds.
This small local sample does not predict lookup time on Spider.

In the invented documentation replies, using decision IDs reduced
compact UTF-8 JSON from 1,674 to 320 bytes for depth and from 1,096 to
234 bytes for carriers. Both produced identical Markdown. Both formats
rejected all five malformed examples per task. The new format also
rejected unresolved decisions. These checks measure fixture size and
validation only. Real model reliability and token use remain unknown.
