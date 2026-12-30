# Trying a provisional revision

**Provisional, awaiting human review** means the exact commit passed
isolated checks on invented records. A bioinformatician still needs to
review the code, tests and documentation. Only a human can merge it
into `main`.

## For the person running the analysis

Use the latest instructions from the coordinator. They include the
`ai-buddy/` branch, full commit ID, pull request link, limitations and
commands. Save the full commit ID alongside your results. If an update
lists your revision as superseded, repeat the affected checks even if
you missed an intermediate update.

1. Start in a writable directory outside the shared checkout. Keep the
   same Bash shell open. The first commands fetch the exact commit into
   a new private directory and compare `FETCH_HEAD` with that ID. Stop
   on any error or mismatch. The shared checkout can stay on `main`.
2. Use the printed environment and input instructions. Keep paths and
   results private. The assistant displays commands. You decide when
   to run them.
3. Check one record by hand using the definition below. Both commands
   scan the whole VCF, so allow time for large files.

### Low depth

For `low_dp_counts.smk`, inspect the separate Snakemake dry run first.
Confirm that `denominator=observed` appears in both commands. Avoid
region mode. To check a percentage in the headerless
`.low_dp_counts.tsv` table, count samples with reported `FORMAT/DP < 10`
and divide by the number with reported depth. For invented depths
`8, 10, .`, expect 50.00%. With all depths missing, expect count 0 and
percentage `NA`. The unchanged default divides by all samples and gives
33.33% for the first example.

### Carriers per alternate allele

For `carrier_counts.py`, use a plain multi-sample VCF with diploid
genotypes. If you need counts of individuals, first confirm that each
person has just one VCF sample column. The printed command links the
input as `demo.vcf` in a fresh directory and names the output
`demo.carriers.tsv`. Each row counts distinct samples for one ALT in
one record. Missing and partial calls are excluded.
For ALT `C,G` and invented calls `0/1`, `1/1`, `1/2` and
`./.`, expect [three carriers of C and one of G](local.md#carrier-counts).
The homozygote contributes one carrier.

## For the coordinator

Keep publication disabled until access to the intended repository and
protection of `main` have been verified. In an authorized process only,
provide `AI_BUDDY_GITHUB_TOKEN` privately. Use the same persistent local
directory with permissions `0700` for `GitHub(directory, authorized=True)`
and `Publisher(directory, github)`. Keep publication receipts outside
the public repository. If the request uses a [staged catalog](handoff.md#use-a-staged-catalog-for-the-next-request),
give the publisher the same trusted file with `catalog_path=snapshot`.

- After [independent checks](handoff.md#inspect-and-check-a-candidate)
  with the [required analysis tools](handoff.md#inspect-and-check-a-candidate), verify
  `report.require_current(branch, publication=True)`. Then
  `publisher.publish(repo, branch, report)` verifies the base, exports
  only reviewed history and opens or reuses the draft pull request.
  An unexpected remote branch or changed `main` blocks publication.
- Use `publisher.instructions(pub, branch, report)` for the requester.
  The coordinator verifies the published revision again before displaying
  commands. If delivery of a push or draft is unclear, check the remote
  branch and pull request before another attempt.
- Send the [draft email](handoff.md#notify-the-human-reviewer).
  [Document and recheck the change](handoff.md#document-and-recheck)
  before publishing the final commit to the same branch and requesting
  GitHub review. Report any superseded commit to the requester.
- After a human merges the change, [verify the merge](handoff.md#verify-a-human-merge)
  before recommending it by default. Keep the final report, publication
  receipt and private reviewer record for that check.

### Follow up after a revision changes

Use `publisher.receipt(request_id)` to read the latest private receipt
without contacting GitHub. It returns `None` if no receipt exists.
For a receipt `pub`, `pub.previous` identifies the immediate predecessor.
`pub.superseded` lists all known earlier revisions, newest first.
Older receipts may record just one predecessor. Recover any earlier
handoffs from private records.

After confirming the current revision, give the requester the updated
`publisher.instructions`. They list every known superseded commit,
so someone who used A can recognize it even if they missed B and now
receive C. Keep a private record of which revisions each requester
received. The reviewer notifications do not contact requesters.

For the [current GitHub review status](handoff.md#notify-the-human-reviewer),
use `journal.live_status(pub, github)`. This reads the live service
without sending a request or changing the delivery journal.

The [publisher](../ai_buddy/publication.py) and [GitHub adapter](../ai_buddy/github.py)
have no operation for approving or merging a pull request.
