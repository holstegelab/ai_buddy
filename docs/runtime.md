# Running isolated checks before handoff

Use the [inspection procedure](handoff.md#5-inspect-and-check-a-candidate)
before running any candidate. These checks accept invented VCF records
only. They use Linux bubblewrap with user and PID namespaces, private
temporary filesystems and no network. If isolation or tool discovery
fails, the review stops.

## Select the analysis tools

Pass the trusted, dedicated analysis environment as a `Path` in
`review(branch, runtime=prefix)`. Keep it unchanged during review.
The Llama environment has a separate argument, `llama_runtime`.
The runner probes the tools inside the same sandbox configuration used
for the checks. The [pinned environment](../ai_buddy/base.py) determines
which versions qualify for publication.

| Checks | Required in the analysis conda prefix | System tools |
|---|---|---|
| Carrier counts | Python 3.11.x, bcftools 1.17 using HTSlib 1.17 | Linux and bubblewrap |
| Low depth | Same tools plus Snakemake 7.x | Also GNU awk or mawk |

This verifies the tools used by the two commands. It does not establish
that every package in the full environment can be installed on another
host. With no prefix, system tools can exercise the examples locally.
Even correct tables then give `runtime_matches=False`.

Each private `review-*.json` records the runtime kind, versions, limits,
commit, expected and observed tables and any failures. The record omits
runtime paths and raw logs. Check `report.require_current(branch,
publication=True)` before offering the candidate to a user. This requires
a passing isolated review on the current commit with matching tools.
Repeat the review after changes or a restart. A saved report alone
cannot authorize publication.

## Rehearse locally

From the ai_buddy project root, choose the dedicated analysis prefix
in place of the example path. The Python launching the tests needs
the normal ai_buddy dependencies. The sibling SNPs_buddy checkout
must contain the pinned pilot revision.

```bash
AI_BUDDY_SANDBOX_TEST=1 AI_BUDDY_TEST_RUNTIME="/example/envs/snp_buddies_env" \
  python -B -m unittest -v tests.test_review tests.test_carriers
```

These variables apply only to the tests. The rehearsal uses private
temporary repositories, fake service clients and invented data. It
expects a controlled oversized log to fail review and block publication.

Every depth workflow gets a targeted dry run and a one-core run for
the default, explicit `all` and `observed` denominators. An unknown
denominator and `observed` with a region must each give a relevant
diagnostic on a dry run. The carrier checks require specific failures
for haploid calls, out-of-range alleles, a missing GT declaration and
an existing output. A filesystem or startup error fails review.

## Limits per isolated command

The [runner](../ai_buddy/runner.py) starts each command with read-only
inputs. Version probes and carrier commands get 30 seconds each.
Snakemake gets 60 seconds per step. A timeout ends the isolated process
tree. Leftover subprocesses also fail review.

- `/work` and `/tmp` each hold up to 32 MiB. Shared memory gets 4 MiB.
- The kernel limits each file, including the combined command log, to
  256 KiB while writing. A full log, a failed command with over 8 KiB
  of diagnostics or a result table over 1 KiB fails the check.
- Each process gets at most 1 GiB of virtual address space. The helper
  samples the private PID namespace roughly every 25 ms and stops the
  check above 1 GiB of combined resident memory or 64 threads. Shared
  pages can count more than once. Sampling can miss short spikes.
  Use host-level resource controls if hard aggregate limits are needed.
