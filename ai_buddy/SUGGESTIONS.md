# ai_buddy work-in-progress review

29 December 2026 · Reviewed the local package, tests and operator guides against [the plan](../PLAN.md) and [project rules](../AGENTS.md). The sibling SNPs_buddy checkout matched the bundled pin `5994c98a35251e3d7987499c5bf10f7fd31709e8`. Paths below are relative to this file unless marked as upstream.

**Recommendation.** Continue the offline pilot. Before enabling paid dispatch or releasing generated scripts, address findings 1–5. The most consequential failures can look like success. The CLI can save a different question, the reviewer can count an unrelated failure as a passed check, and the ledger can release funds too soon.

**Presenting on Spider?** [Rehearsal and setup](#spider-track-rehearsal) · [45-minute plan](#what-to-show-and-when) · [Answer key](#answer-key-for-the-facilitator) · [Demo commands and fallback](#ten-minute-demo-and-fallback)

## What is already working

| Area | Current state |
|---|---|
| Local lookup and questions | Five pinned scripts, two command builders and three manual entries. The questionnaire works without model weights. Optional Llama sessions keep a topic hint. The assistant displays commands and leaves analysis to the user. |
| Change requests | The bundled pin supports two local specifications. One adds an observed-depth denominator with `NA` for no observations. The other requests diploid carriers per ALT. Both exclude private input paths. `ask` makes no paid calls. |
| Writer and review | There is a Messages client, a transactional SQLite ledger, isolated Git history, independent inspection and synthetic checks. Simulated results cannot authorize publication. A changed commit requires a new review. |
| Publication and rollout | Draft publication, documentation, separate email and GitHub records, human merge verification and staging a new catalog are implemented as operator calls. [The handoff guide](../docs/handoff.md#operator-handoff) describes the sequence. Saving a request does not start a dispatcher. |

## Fix before relying on the result

### 1. High · Contradictory questions can produce a command or a queued request

[__main__.py](./__main__.py) lines 132–183, 196–222 and 252–320. I reproduced these outcomes with the offline CLI harness and temporary queues.

| Question | Explicit options, abbreviated | Actual result |
|---|---|---|
| “low DP excluding missing values from denominator” | Low depth, 10, ignore, all | Exit 0 and a command for all samples. For `8, 10, .` this gives 33.33% instead of 50.00%. |
| “carriers among cases only” | Carriers, diploid, exclude, request change, queue | Exit 4 and a saved specification for **every** sample. The subset is lost. |
| “Cohort allele frequencies only for PASS records, min DP 50” | Cohort AF, minimum DP 30 | Exit 0 and a command using 30. The script ignores FILTER. |
| “count carriers with no depth filter” | Carriers, diploid, exclude | Exit 3 even though this matches the stated scope. |

The keyword checks differ across tasks. Cohort AF has no equivalent of `_conflict`, and the carrier check rejects even a negated filter. Compare clear constraints with the resolved options before recommending or saving. For unresolved scope, show the full calculation and request clarification. In batch mode return 3 with no command or queue file. Keep flags-only requests working. Add these cases to [test_cli.py](../tests/test_cli.py) and [test_carriers.py](../tests/test_carriers.py).

### 2. High · The pinned cohort tool can report incorrect statistics

This affects recommendations from [pilot.py](./pilot.py) lines 158–207. Both calculations below are in the **upstream** `cohort_af_pvalues.py` at the reviewed pin.

- **Very small Fisher p-values.** Lines 200–220 add an absolute `1e-15` tolerance to the observed table probability. For allele counts `[[40, 0], [0, 40]]`, only the two extreme tables qualify. The exact two-sided value is `2 / C(80, 40) ≈ 1.86e-23`. Recalculating the pinned formula includes eight tables and gives **1.83e-15**. The existing synthetic AF example does not detect this.
- **Invalid allele indices.** Lines 145–157 and 445–449 count all parsed alleles in the denominator before checking the ALT range. At a one-ALT site, a passing `0/2` alone contributes two called alleles, zero ALT copies and no missingness. This looks like a valid AF of zero.

Flag these limitations in the recommendation and route affected comparisons to manual review. Before treating those outputs as verified, add independent tests for extreme and ordinary tables, a complete out-of-range GT and valid multiallelic calls. Keep the upstream fix and new pin subject to human review.

### 3. High · An unrelated error can satisfy a required negative test

[review.py](./review.py) lines 166–170, 188–204 and 236–252, [carrier_checks.py](./carrier_checks.py) lines 27–33. I checked the diagnostic logic without executing candidate code.

- `_diagnosed(b"Read-only file system: demo.region", True)` returns true. The substring `only` and the filename supply both matches.
- In the missing-GT case, a simulated exit 1 with only `bcftools: unexpected I/O error` and no output returned `rejected`, the expected pass value.

Require a diagnostic specific to the invalid option or input. Reject generic tool, filesystem and startup failures. Test that both examples fail review, then verify the intended rejections in isolation. Apply the same explicit `all` and invalid-setting checks to familiar depth fixtures. Lines 350–351 currently omit them for known digests.

### 4. High · Settlement can free money that a later bill consumes

[budget.py](./budget.py) lines 154, 280–337 and 339–383, [handoff.py](./handoff.py) lines 83–100 and 175–186. The reservation transaction handles concurrency correctly. The gap comes after a reply.

I reproduced this with the two supported requests, fake rates and a temporary ledger. With $96 already committed, reserve $4 for depth. Usage estimates $3, so the ledger accepts a $1 carrier reservation. Reconcile the first call at $4 and the total becomes **$101 committed**. The first bill was within the original reservation. The same calculation controls cumulative request approval. Separately, a fake nonempty patch with zero input and output tokens returned `received` and an estimate of $0.

Keep the greater of the reservation and estimated cost committed until final reconciliation, or explicitly bound and retain the uncertainty. Hold inconsistent usage for investigation. Test both balances, the $5 approval boundary, zero-token replies and eventual release after confirmed billing. An actual charge above the reservation also needs a visible operator alert.

### 5. High · A paid call can start when review is guaranteed to stop

[handoff.py](./handoff.py) lines 37–52 and 126–170, [review.py](./review.py) lines 303–313. In a disposable snapshot I added a blank line to the environment YAML and updated its catalog blob and revision. Lookup succeeded. Carrier dispatch made one fake generation call and returned `received`. Inspection then stopped with `unexpected base environment` before any test could run.

Share a check for supported base files and environment between preparation and review. Run it before token counting and again before reservation. A valid but unsupported pin should leave the request local with a specific reason and zero calls. Retain the independent check at review time.

## Failure modes to address before rollout

### 6. A documentation edit can disable the entire catalog

[documentation.py](./documentation.py) lines 272–284 and [catalog.py](./catalog.py) lines 150–164. I loaded a disposable extended pin, then changed only a heading in the in-memory renderer. Reloading the identical snapshot raised `CatalogError`. Every lookup depends on the current template reproducing old merged notes byte for byte, including lookups for unrelated scripts.

Keep strict validation when publishing. For installed pins, retain a versioned validator or bind the reviewed notes blob to the source digest and contract version at promotion. Test an old pin with a newer renderer, and confirm altered source or notes still fail.

### 7. The test suite assumes the original gaps will always exist

[tests/fakes.py](../tests/fakes.py) lines 70–84, [test_catalog.py](../tests/test_catalog.py) lines 21–33 and 72–78. With an observed-depth pin, the setup call to `Gap.confirm` raises “Reuse the reviewed command.” The catalog test also assumes every entry beyond the original two is manual. The integration rehearsal uses a staged file while leaving the bundled pin unchanged, so it misses installation failures.

Use a stable baseline for historical change tests and a separate suite for the installed pin. Exercise depth-first, carriers-first and both installed. With the sibling checkout simulated as absent, discovery marked **39 of 120** tests for skipping. Make missing fixture coverage visible in the rollout check.

### 8. “Queued locally” can leave the dispatcher unable to read the request

[queue.py](./queue.py) lines 11–42, [handoff.py](./handoff.py) lines 190–209 and [local setup](../docs/local.md#save-a-change-request). I changed an existing identical temporary record to mode `0644`. Re-enqueue succeeded, but `read_pending` refused it. Also, a requester’s `0700` directory on one host may be inaccessible to the dispatcher account on another. The key alone cannot retrieve it.

Use the same validation for existing records on write and read. Document how the canonical JSON reaches the dispatcher without opening the private directory to others. Distinguish “saved on this machine” from “accepted by dispatcher.” Test a duplicate, a permission mismatch and a restart after intake.

### 9. Corrections can repeat the original failure

[handoff.py](./handoff.py) lines 54–80 and 123–124, [carriers.py](./carriers.py) lines 44–64. Every depth correction asks about the denominator. Every carrier correction mentions distinct carriers and incomplete calls. Neither tells the writer if the actual failure was a malformed patch, an overwrite or a missing diagnostic. The integration test supplies a corrected fake reply directly.

Map confirmed failures to a short list of reviewed correction messages. Keep the approved-message digest check, original billing ID and explicit authorization for each attempt. Never forward raw logs. Test that different failure categories produce different approved prompts and that an unknown cause stays local.

### 10. Review evidence does not establish runtime parity or resource bounds

[review.py](./review.py) lines 102–149, 173–255 and 382–390. The pinned environment file is checked, but the runner can use system tools. The report records `bubblewrap` without the actual tool versions. The [workstation notes](../docs/handoff.md#workstation-verification) already distinguish bcftools 1.19 from the requested 1.17. Timeouts and a final table size check leave memory, process count and temporary disk growth unbounded by this code.

Record the interpreter, tool versions and runtime choice without private paths. Verify the advertised environment before offering it. Bound resources for the whole process group and cap log capture while writing. Test a controlled resource-limit failure and confirm it blocks release.

### 11. A requester can miss a superseded revision

[publication.py](./publication.py) lines 133–140 and 228–243, [notifications.py](./notifications.py) lines 85–95 and 228–235. The receipt retains one previous revision. The journal tracks the reviewer. If a requester received A, missed B and next sees C, the instructions mention only B. Also, replaying a completed GitHub event returns its historical state without checking the live PR. I reproduced `requested` on replay after the fake service marked the publication stale.

Keep replay idempotent. Offer a separate read-only status check and retain a private revision history or handoff checklist keyed by request. Verify A → B → C across a restart, with no duplicate sends and an explicit warning for anyone still using A.

## Optimizations worth measuring

| Where | Suggested change and check |
|---|---|
| Session lookup · [__main__.py](./__main__.py) lines 338–342, [catalog.py](./catalog.py) lines 112–164 | Two full lookups took 1.59 and 1.56 seconds on this shared mount, versus 0.035 and 0.033 seconds for a disposable local snapshot. Try a verified local mirror or batch Git reads. Check refs on each turn and preserve rejection of changed or missing objects. Measure repeated-turn latency before and after. |
| Cohort comparisons · upstream `cohort_af_pvalues.py` lines 541–558 | TSV-only runs accumulate plot points for every pair. Ten cohorts and one million output rows can mean 45 million stored points. Show the pair count before the scan. Verify a reviewed streaming implementation keeps memory bounded with plotting disabled and produces identical TSV rows. Warn that a late error can leave a partial table because the final path is opened before iteration. |
| Documentation · [documentation.py](./documentation.py) lines 49–61 and 287–322 | The model copies long predefined rows verbatim. Return ordered decision IDs and any unresolved IDs instead. Render approved prose locally, keep the full expected-table check, and reject missing, duplicate or unknown decisions. Compare response length and rejection rate on both tasks. |

## Spider track rehearsal

**Alleles or people? · 45 minutes · Georgii leads, Marc can take the library search.** Follow Plan 1 from `spider_track_plans.md` using the timing in `spider_alleles_facilitator.md`. One person types while pairs do the arithmetic. Participants can join without logging in.

### Before the room fills

- [ ] Print `spider_alleles_worksheet.pdf` on A4, one per person. Keep this key off the projector. Open a local copy of Conway et al. (2018) on page 5 and enlarge Table 2b.
- [ ] Prepare two terminal tabs on Spider. In the first, run the search in advance and leave the results visible. The local search and lookup took about a minute through the workstation mount. If Conway is missing from the first three hits, use the DOI directly. The filter on `show` hides the contributor and storage paths that `--brief` still prints.

```bash
export RESEARCH_LIBRARY=/project/holstegelab/Share/literature/library
LIT=/project/holstegelab/Software/lit-research-agent/bin/lit
"$LIT" search rs72824905 --mode keyword --fulltext -k 3
"$LIT" show 10.1186/s13024-018-0289-x --brief | grep -E '^  (Title|Source|Ids):'
```

- [ ] In the second tab, start in the **parent** of the Python package. Check for `cohort_af_pvalues.py` and the full revision at the top of this review. Check the projected view for private paths, including the Git export line.

```bash
cd /project/holstegelab/Share/ai_buddy
conda activate ai_buddy
python -B -m ai_buddy catalog --search cohort_af
```

- [ ] Rehearse questions 1–3 of `ai_buddy_pre_workshop_checklist.md` by trying both requests below, then repeating the first with **no**. Expect exit codes **0, 4, 3** in that order. Check each with `echo $?` immediately afterwards. A rejection should list candidates and stop. If lookup fails, the pin changes without a fresh rehearsal, or the wording differs unexpectedly, use the printed fallback. This session uses the built-in questionnaire. It needs no model weights, GPU or job submission.

### What to show and when

| Minutes | Presenter cue |
|---|---|
| 00–04 | “If G occurs in 1% of control alleles, how many of 1,000 people carry it?” Vote **10 / 20 / need more information**. Save the answer. |
| 04–09 | Introduce `lit` for finding evidence, SNPs_buddy for scripts and ai_buddy for choosing a script. Ask pairs to finish “I want one row per ___, with ___ for each group.” |
| 09–14 | Find `rs72824905`. Ask someone to point to **PLCG2 → Table 2b → Replication AD** and read the GG, CG, CC headings. |
| 14–22 | Worksheet 1. Start with controls. One partner counts copies, the other counts carriers. Resolve the opening vote using the published genotypes below. |
| 22–26 | Worksheet 2. Swap roles. Give pairs 90 seconds to explain how both groups can have AF 0.5 yet different carrier counts. |
| 26–36 | Run the two dialogues below. Let the room decide which worksheet option to circle before revealing each answer. |
| 36–42 | Worksheet 3. Predict whether G frequency will be lower in cases in an independent cohort. Specify the numerator, denominator and missing-call rule. Ask what finding would challenge the prediction. A precise estimate in the opposite direction is one example. |
| 42–45 | Swap notes. Can another pair locate the row and reproduce one fraction? Collect one confusing phrase and one missing feature. Finish with “Before I trust this suggestion, I need to know ___.” Keep notes private. |

### Answer key for the facilitator

[Conway et al., Table 2b](https://doi.org/10.1186/s13024-018-0289-x) gives the following replication counts. Each complete diploid call contributes two copies. GG contributes two G copies and one carrier.

| Group | GG / CG / CC | G copies / called copies | Carriers / genotyped people |
|---|---|---|---|
| AD cases | 0 / 19 / 1,458 | 19 / 2,954 = 0.64% | 19 / 1,477 = 1.29% |
| Controls | 0 / 29 / 1,458 | 29 / 2,974 = 0.98% | 29 / 1,487 = 1.95% |

**The vote has two stages.** Allele frequency alone leaves the number of GG people unknown. The observed control genotypes give **about 20 carriers per 1,000 similar people**. If asked, the replication Fisher *p* is 0.192. The larger AD row gives 0.008. The replication row alone cannot establish protection.

**Switch explicitly to invented groups.** Each entry is one person. Exclude unknown calls from both fractions and keep them in the missingness denominator.

| Worksheet group | G frequency | Carrier proportion | Missing |
|---|---|---|---|
| A · GG, CC, unknown | 2/4 = 50% | 1/2 = 50% | 1/3 = 33.33% |
| B · CG, CG | 2/4 = 50% | 2/2 = 100% | 0/2 = 0% |

### Ten-minute demo and fallback

**26–32 · Frequencies by group.** Run this request alone. Enter each reply at its prompt.

```bash
python -B -m ai_buddy ask "Compare allele frequencies between groups A and B" \
  --vcf /example/demo.vcf --cohort A=/example/a.tsv --cohort B=/example/b.tsv
```

**yes → 2 → yes → 0** confirms scope, sample ID column, header and no depth filter. The worksheet has no depth measurements. The earlier outline and catalog example use **30**, which would require DP. Point to both cohorts, `--min-dp 0` and `cohort_af_pvalues.py`. Circle **Reviewed command**. Ask which allele the script counts and whether the groups overlap. The printed **0.75** uses a different example. Show the worksheet’s **0.5 and 0.5** as hand calculations. Stop at the recommendation.

**32–36 · Whole-file carrier count.** Ask the room to watch for the group labels.

```bash
python -B -m ai_buddy ask "Count carriers of each alternate allele" --request-change
```

**yes → diploid → exclude** confirms only the narrower whole-file question. Circle **Change preview**. Exit 4 is expected. Point to `"scope": "whole"`. The worksheet has three carriers overall, one in A and two in B. Group-specific proportions still need group membership, a rule for repeated samples and a denominator of genotyped people per group. The pilot’s multiallelic example counts three carriers of ALT 1 and one of ALT 2. The labels refer to alleles.

**Stop at the preview.** Leave out `--queue`. Never run the displayed analysis commands on the invented paths. Keep questions guided. If someone asks for cases only or PASS with DP 50, invite them to spot the dropped condition in finding 1. Decline that scope. An age-adjusted regression also needs a different analysis.

**If the terminal fails**, read “I can suggest allele frequencies and missingness for each group” and “I can preview a carrier count across the file.” Have pairs circle the two worksheet choices and name what is missing. **If five minutes behind**, give the case fractions, let pairs calculate controls and read the second summary aloud. Preserve the invented comparison and closing question.

**Rehearsal evidence.** I checked the worksheet against the library PDF, recalculated the fractions and ran the checklist locally. The exit codes matched the recorded observations, including the two known mismatches in questions 6–7. A read-only local search returned Conway first. Live Spider access, the named Conda environment and projector visibility still need a room check.

## Compute on Spider

**Protect saved requests first.** The [queue examples](../docs/local.md#save-a-change-request) use `mktemp -d`. Inside a Spider job that can put the only copy of a request on temporary storage. A user can see “Queued locally” and lose the JSON on leaving the allocation. [Compute on Spider, section 5.2.4](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html#using-local-scratch) describes the lifetime of `$TMPDIR`.

- For a real request, choose a persistent private directory with mode `0700` and confirm dispatcher intake before ending the session. Keep the SQLite ledger, private branches and delivery records on the dispatcher’s persistent local disk.
- Use job scratch for disposable, I/O-heavy work. [The command builder](./pilot.py) creates its work directory under the current directory. Starting in scratch puts the result there too. Copy verified outputs to approved persistent storage before exiting. A symlink to a shared VCF still reads the shared file.

### Match the allocation to the task

Keep login-node checks small. Run Llama and isolated synthetic tests on a worker. Users start their own sessions and submit any batch jobs. The assistant should only display commands. Check current availability and limits with `sinfo` and `scontrol show partitions`. See [Spider’s allocation and partition guide](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html).

| Task | Recommendation for ai_buddy |
|---|---|
| CPU session | The [two-hour example](../docs/local.md#cpu-session) fits `normal`. Make the single node explicit with `--nodes=1`. For testing, `short` allows two jobs per user, up to eight cores per job and 12 hours. The eight-thread example already reaches its core limit. |
| GPU session | The [four-CPU example](../docs/local.md#gpu-session) fits `gpu_a100_22c` with `--gpus=a100:1`. Confirm GPU access first. Switching to `gpu_a100_mig` requires reducing both CPU count and threads to at most three per slice. Check model fit in 20 GB of device memory and verify offload. See [GPUs on Spider](https://doc.spider.surfsara.nl/en/latest/Pages/gpu_on_spider.html). |
| Whole-file analysis | Size the user’s batch job separately. The displayed depth workflow uses `--cores 1`. Keeping an eight-core Llama session or a GPU allocated for that scan wastes resources. |

### Check on a worker before rollout

1. Match `--threads` to `$SLURM_CPUS_PER_TASK` when set. Both session examples request `--mem=16G` for the node. This is host RAM. The Slurm wall time covers the session, while `--timeout 300` covers one reply including initial loading. See [Slurm resource options](https://slurm.schedmd.com/srun.html).
2. Run the [isolated worker check](../docs/local.md#optional-linux-worker-check) and [synthetic rehearsal](../docs/handoff.md#run-offline-checks) on the intended partition. If isolation fails, keep publication disabled. For a persistence check, save an invented request and verify it can be reopened after the allocation ends.
3. Record the job ID before leaving. Use `/quit` for Llama and `exit` for the allocated shell. With the recorded ID in `job_id`, inspect [Slurm accounting](https://slurm.schedmd.com/sacct.html) using `sacct -j "$job_id" --format=JobID,Partition,AllocCPUS,Elapsed,MaxRSS,State,ExitCode`. Use the step rows, where available, to tune the next request.

These notes compare the published guidance with the project examples. No Spider allocation was started.

## Verification and limits

- **Default suite** ran from the project root using Python 3.10.13 with bytecode writes disabled. `python -m unittest discover -s tests -t .` discovered 120 tests. 114 passed and six opt-in sandbox tests were skipped.
- **Separate checks** used temporary repositories, fake clients, synthetic examples and in-memory substitutions. The Fisher comparison used the formula in the pinned source and an independent combinatorial calculation.
- **Isolation unavailable here.** The opt-in integration rehearsal stopped at the first isolated depth dry runs. The separate stub Llama worker check failed at startup. Both installed Bubblewrap binaries failed a minimal isolation check with `loopback: Failed RTM_NEWADDR: Operation not permitted`. No unsandboxed substitute was used for these checks. This does not establish how the target HPC host behaves.
- **Unverified here** are real model inference, GPU offload, the exact analysis environment, the optional writer SDK check and live services. The active Python environment lacked `anthropic` and `httpx2`. No paid requests, public pushes, notifications, scheduler submissions or analyses on research files were made.
