# Operating the handoff

This page is for the operator who sends an agreed request to Claude and takes
the result through review and publication. Every stage is a separate Python
call. Nothing starts by itself, and the `ask` command never spends credits.

| Stage | Call | Continue only if |
|---|---|---|
| 1. Take in the request | [`pending_branch`](#open-a-pending-request) | It validates and a copy is kept beside the ledger |
| 2. Ask Claude for a patch | [`dispatch`](#hosted-generation) | The status is `received` |
| 3. Check it | [`review`](#inspect-and-check-a-candidate) | `report.require_current(branch, publication=True)` passes |
| 4. Publish a draft and email the reviewer | [`publisher.publish`](publication.md#for-the-coordinator), [`journal.draft`](#notify-the-human-reviewer) | The draft pull request is confirmed |
| 5. Document it and check again | [`draft_notes`, `attach_notes`, `review`](#document-and-recheck) | The final commit passes |
| 6. Publish the final commit and request review | `publisher.publish`, [`journal.ready`](#notify-the-human-reviewer) | A bioinformatician approves and merges |
| 7. Update the catalog | [`refresh_catalog`](#verify-a-human-merge) | The merged code equals the reviewed branch |

Use one dispatcher and one ledger for the whole lab. Keep the inbox, ledger,
private branches, receipts and notification journal on persistent local disk
in directories with mode `0700`, outside the public checkout.

## Open a pending request

Receive the unchanged `<key>.json` and its full key through the approved
private channel. Store it with mode `0600` in the private inbox.

```python
from decimal import Decimal
from pathlib import Path

from ai_buddy.budget import Ledger
from ai_buddy.handoff import dispatch, pending_branch

ledger = Ledger(Path("/example/private/ledger.sqlite3"))
branch = pending_branch(repo, ledger, key, directory=private_inbox)
draft = dispatch(repo, branch, ledger)
print(draft.status, draft.reason)
```

`pending_branch` checks the file against the current catalog and keeps a copy.
Tell the requester their request arrived only after this succeeds. After a
restart, call it again without `directory`. The branch lives in a private bare
repository, so the shared checkout stays untouched.

Without a client, `dispatch` returns `local_only` and spends nothing. With
`unsupported_base`, read `draft.reason` and recheck the
[supported source and environment](../ai_buddy/base.py).

## Spending

The [ledger](../ai_buddy/budget.py) enforces two limits before each call. It adds
earlier charges, outstanding reservations and the new reservation with its
safety margin.

| Limit | Rule |
|---|---|
| One request, including its corrections | Up to $5 is automatic. Above $5 through $10 needs a bioinformatician's approval of the total. Above $10 is blocked. |
| The whole lab, per UTC month | At most $100. An unknown balance blocks every call. |

- **Set the month** with `ledger.set_month("YYYY-MM", allowance=..., other=...)`.
  `other` is spending outside this ledger. Amounts are `Decimal` USD.
- **Record an approval** with `ledger.record_approval(request_id, Decimal("6"))`
  after checking it privately. `ledger.identify(branch.gap)` gives the request ID.
  Zero revokes an approval. Approval to spend never authorizes a merge.
- The request ID survives rebases, corrections and new months. A different
  denominator or all-missing policy is a different request.

### Settle each call

| State of a call | Amount held |
|---|---|
| Pending, timed out or without trustworthy usage | The full reservation |
| Usage returned, bill not yet confirmed | The larger of the reservation and the estimate |
| Bill confirmed with `reconcile` | The billed amount |

With $96 committed this month, a $4 reservation leaves nothing for others. If
the provider bills $3, $1 becomes available again.

1. Inspect calls with `ledger.history(request_id)`. The ledger warns if a cost
   exceeds its reservation.
2. If a worker crashed, first make sure it has stopped. A generation call can
   run for up to 10 minutes. Then use `ledger.finish(call_id, outcome="interrupted")`.
3. Enter the provider's final charge once with
   `ledger.reconcile(call_id, Decimal("3"))`. Never assume zero after a timeout
   or a rejected patch.
4. If every earlier call failed, timed out or was interrupted **and** was confirmed
   at exactly $0, you can send the original request again. A pending call, or one
   without trustworthy usage, returns `held` for repeats and corrections until you
   reconcile it. Otherwise a repeat returns `duplicate`, and you need a
   [correction](#request-one-correction).

Never retry automatically. A timed-out call may still be charged.

## Hosted generation

Only the authorized dispatcher needs the [writer environment](../environment-writer.yml).

```bash
conda env create -f environment-writer.yml
conda activate ai_buddy_writer
python -m unittest tests.check_writer_sdk
```

The check uses an invented key and in-memory replies. Before a real call, verify
HTTPS access to `api.anthropic.com`, the model, its rates and the credits. Supply
`ANTHROPIC_API_KEY` only to this process.

```python
from ai_buddy.budget import Rates
from ai_buddy.client import hosted_client

rates = Rates(model, input_usd, output_usd)  # verified USD per million tokens
with hosted_client(authorized=True) as client:
    draft = dispatch(repo, branch, ledger, client=client, rates=rates,
                     max_tokens=8192, margin=Decimal("0.10"))
```

- `hosted_client` yields `None`, and the request stays local, without explicit
  authorization, a key or the pinned SDK, or if `ANTHROPIC_CUSTOM_HEADERS` is set.
  It ignores proxy settings, refuses redirects, waits up to 10 minutes and
  never retries.
- Only fixed prompts with an approved digest are sent. They hold instructions,
  public code excerpts and invented examples in at most 2,048 bytes. Token counting
  also sends this text to Anthropic.
- The source, branch and funds are checked before counting and again before
  the one generation call.
- The reply must come from the requested model, end normally, report its usage
  and contain one text block. Thinking blocks are ignored but count toward
  `max_tokens` and the bill. The patch may change only the agreed file, in at most
  8,192 bytes.
- `received` means a private commit awaits review. A rejected reply can still
  cost money.

### Request one correction

Find the cause locally and choose one approved reason. Never send logs or
free text. If no reason fits, keep the request local.

| Reason | When to use it |
|---|---|
| `patch_format` | The reply was a malformed diff. |
| `diagnostic` | An invalid field or option is not named on rejection. |
| `depth_counts` | Low depths or an empty observed denominator are handled wrongly. |
| `carrier_counts` | Distinct samples per ALT or incomplete calls are counted wrongly. |
| `overwrite` | The carrier script does not preserve an existing output. |

Add `correction_of=last_call_id, correction_reason="diagnostic"` to `dispatch`.
`last_call_id` is the last `id` in `ledger.history(request_id)`. The correction gets its own reservation under the
same request, and its patch replaces the earlier one. Review it from the start.

## Inspect and check a candidate

The [reviewer](../ai_buddy/review.py) checks the changed paths, file modes and
history, then runs the code on invented records in a sandbox without network.
Two known depth fixtures are already inspected. For any other code:

1. Read the whole change. Check paths, dependencies, resource use and input
   preservation.
2. Pass `inspection=Inspection(commit, digest)` for that exact commit and SHA-256
   digest, plus `model=` and `llama_runtime=`. A fresh local Llama session then
   derives the expected results independently.
3. Pass the dedicated analysis environment as `runtime=prefix`.

```python
from ai_buddy.review import Inspection, review

report = review(branch, runtime=prefix, inspection=inspection,
                model=model, llama_runtime=llama_runtime)
report.require_current(branch, publication=True)
```

Llama uses four CPU threads and 120 seconds by default. Change them with
`llama_threads` and `llama_timeout` here, or `threads` and `timeout` in `draft_notes`. On a GPU, use the CUDA
prefix and `gpu_layers=-1`. An uncertain review stops and needs a bioinformatician.

| Checks | Analysis environment | System |
|---|---|---|
| Carrier counts | Python 3.11, bcftools 1.17 with HTSlib 1.17 | Linux and bubblewrap |
| Low depth | The same plus Snakemake 7 | Also GNU awk or mawk |

System tools can run the examples, but they give `runtime_matches=False`
and never authorize publication. Each command gets 30 seconds, or 60 for
Snakemake. It gets 32 MiB each in `/work` and `/tmp`, files up to 256 KiB, 1 GiB
of memory and 64 threads. Memory is sampled, so use host limits if you need
a hard bound.

A private `review-*.json` records the commit, tool versions, tables and errors.
It is history only. Repeat the review after a restart or any change.

### Expected depth results

| Site | Sample depths | Below 10 | `all` | `observed` |
|---|---|---:|---:|---:|
| chr1:101 | `8, 10, .` | 1 | 33.33% | 50.00% |
| chr1:102 | `., ., .` | 0 | 0.00% | NA |
| chr1:103 | `0, 9, 14` | 2 | 66.67% | 66.67% |
| chr1:103 | `., 4, .` | 1 | 33.33% | 100.00% |

Both records at position 103 must stay separate. An unknown denominator, or
`observed` in region mode, must fail with a relevant message.

### Expected carrier results

The [agreed interface](../ai_buddy/carriers.py) is one new file, `carrier_counts.py`.

```bash
python -I -B carrier_counts.py --vcf demo.vcf --output demo.carriers.tsv
```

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

The [checks](../ai_buddy/carrier_checks.py) also confirm that the input is
unchanged and an existing output is never overwritten.

## Document and recheck

After the draft pull request opens, a separate local Llama session orders the
approved explanations for the notes.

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

Here `runtime` is the Llama prefix. Missing, duplicate, unknown or unresolved
decision IDs block the notes. `attach_notes` writes `docs/low_dp_counts.md`
or `docs/carrier_counts.md` on the branch. The old report cannot authorize the
new commit, so [review it again](#inspect-and-check-a-candidate). Then give the
new report to `publisher.publish` to update the same pull request.

## Notify the human reviewer

The [journal](../ai_buddy/notifications.py) tracks the email and the GitHub
request separately, for one reviewer per request. Open it with
`journal = Notifications(Path("/example/private/notifications.sqlite3"))` from
`ai_buddy.notifications`, and reuse that file after every restart. A new file
forgets what was already sent.

1. Set `AI_BUDDY_REVIEWER_LOGIN` and `AI_BUDDY_REVIEWER_EMAIL` privately. Pin the
   pair with `journal.select(pub, Reviewer.from_env())`.
2. After the draft opens, call `journal.draft(pub, github, mailer)`. Create
   `mailer` with `SMTPMailer.from_env(authorized=True)`, which reads
   `AI_BUDDY_SMTP_HOST`, `_FROM`, `_USER`, `_PASSWORD` and optionally `_PORT`
   (465 by default, TLS from the start).
3. After the final commit is published, call `journal.ready(pub, github)`. It
   marks the pull request ready and requests the review.

| Result | What to do |
|---|---|
| `accepted`, `requested`, `reviewed` | Nothing. Repeating the call sends nothing. |
| `unconfigured`, `missing_reviewer`, `unavailable` | Check the private settings and the service. |
| `stale`, `not_ready` | Check the branch, base, notes and report. |
| `superseded` | A new commit needs its own request. Call `ready` with the final revision. |
| `failed` | Fix the cause, then use `retry=True`. |
| `ready` | The pull request is marked ready but no review is requested yet. Call `journal.ready` again. |
| `uncertain` | The service may have accepted it. Stop any active sender, then check the service's records. Only with evidence use `journal.reconcile(pub, event, accepted=...)`. Otherwise leave it uncertain. |

`journal.status(pub, event)` reads the stored result. `journal.live_status(pub, github)`
reads GitHub without sending anything. `absent` does not authorize a resend.

## Verify a human merge

Check out the merged `main` separately, with enough history to reach the
reviewed base. After a restart, repeat `review` first.

```python
from ai_buddy.rollout import refresh_catalog

refresh_catalog(
    repo, branch, final_report, final_publication,
    publisher=publisher, notifications=journal, destination=destination,
)
```

The [verification](../ai_buddy/rollout.py) requires a protected `main`, a still valid
approval of the tested commit by the designated person, and a human merge whose
files equal the reviewed branch. It writes a new catalog file and changes nothing
else. If anything is missing, keep the previous catalog.

[Look up](local.md#the-reviewed-catalog) the same question with the new file. It
must return the command with exit code 0. The maintainer then decides when to
install it. Each new entry ties its notes to the reviewed source, so do not edit
`reviewed_notes` by hand.

### Use a staged catalog for the next request

Keep the same ledger. Pass the staged file as `--catalog "$snapshot"` to the
command line and as `catalog_path=snapshot` to `pending_branch`, `dispatch`,
`prepare` and `Publisher`. For the next merge use `refresh_catalog(..., current=snapshot)`
with an unused destination.

## Run offline checks

```bash
python -m unittest discover -s tests -t .
```

The tests use invented data, disposable repositories and fake services. Without
the sibling `../SNPs_buddy` checkout, about a third of them skip. Eight sandbox tests are
skipped by default.

**Before rollout, run everything with no skips** on Linux with bubblewrap. Replace
the example with the dedicated analysis environment.

```bash
AI_BUDDY_SANDBOX_TEST=1 AI_BUDDY_TEST_RUNTIME="/example/envs/snp_buddies_env" \
  python -m tests.check_rollout
```

Exit code 0 is the only pass. Code 1 means a failure or a skipped test, and code 2
a missing checkout or setting. The [Llama worker check](local.md#optional-linux-worker-check)
and the [SDK check](#hosted-generation) run separately.

Then, on the intended Spider node, repeat this rehearsal, try real Llama inference
with invented input, and save, take in and reopen one invented request after the
allocation ends. If any of these fail, keep publication disabled. The remaining
items are in the [design decisions](../PLAN.md#before-live-use).
