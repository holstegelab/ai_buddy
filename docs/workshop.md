# Spider workshop

Rehearsal notes for the 45-minute session, kept from the 29 December 2026 review. The examples use SNPs_buddy at the bundled pin `5994c98a35251e3d7987499c5bf10f7fd31709e8`. No Spider allocation was started while writing them.

[Before the room fills](#before-the-room-fills) · [What to show and when](#what-to-show-and-when) · [Answer key](#answer-key-for-the-facilitator) · [Demo and fallback](#ten-minute-demo-and-fallback) · [Compute on Spider](#compute-on-spider)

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

- [ ] In the second tab, start in the **parent** of the Python package. Check for `cohort_af_pvalues.py` and the full revision at the top of this page. Check the projected view for private paths, including the Git export line.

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

**Stop at the preview.** Leave out `--queue`. Never run the displayed analysis commands on the invented paths. Keep questions guided. If someone asks for cases only or PASS with DP 50, the assistant either stops or names the words it cannot cover and asks whether to continue. Answer **no**. An age-adjusted regression also needs a different analysis.

**If the terminal fails**, read “I can suggest allele frequencies and missingness for each group” and “I can preview a carrier count across the file.” Have pairs circle the two worksheet choices and name what is missing. **If five minutes behind**, give the case fractions, let pairs calculate controls and read the second summary aloud. Preserve the invented comparison and closing question.

**Rehearsal evidence.** I checked the worksheet against the library PDF, recalculated the fractions and ran the checklist locally. Checklist questions 6–7 recorded two mismatches that have since been fixed. Both now return 3 with no command. A read-only local search returned Conway first. Live Spider access, the named Conda environment and projector visibility still need a room check.

## Compute on Spider

**Protect saved requests first.** A queue directory inside `$TMPDIR` disappears with the allocation, even after “Queued locally”. [Compute on Spider, section 5.2.4](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html#using-local-scratch) describes the lifetime of `$TMPDIR`.

- For a real request, choose a persistent private directory with mode `0700` and confirm dispatcher intake before ending the session. Keep the SQLite ledger, private branches and delivery records on the dispatcher’s persistent local disk.
- Use job scratch for disposable, I/O-heavy work. [The command builder](../ai_buddy/pilot.py) creates its work directory under the current directory. Starting in scratch puts the result there too. Copy verified outputs to approved persistent storage before exiting. A symlink to a shared VCF still reads the shared file.

### Match the allocation to the task

Keep login-node checks small. Run Llama and isolated synthetic tests on a worker. Users start their own sessions and submit any batch jobs. The assistant should only display commands. Check current availability and limits with `sinfo` and `scontrol show partitions`. See [Spider’s allocation and partition guide](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html).

| Task | Recommendation for ai_buddy |
|---|---|
| CPU session | The [two-hour example](local.md#cpu-session) fits `normal`. Make the single node explicit with `--nodes=1`. For testing, `short` allows two jobs per user, up to eight cores per job and 12 hours. The eight-thread example already reaches its core limit. |
| GPU session | The [four-CPU example](local.md#gpu-session) fits `gpu_a100_22c` with `--gpus=a100:1`. Confirm GPU access first. Switching to `gpu_a100_mig` requires reducing both CPU count and threads to at most three per slice. Check model fit in 20 GB of device memory and verify offload. See [GPUs on Spider](https://doc.spider.surfsara.nl/en/latest/Pages/gpu_on_spider.html). |
| Whole-file analysis | Size the user’s batch job separately. The displayed depth workflow uses `--cores 1`. Keeping an eight-core Llama session or a GPU allocated for that scan wastes resources. |

### Check on a worker before rollout

1. Match `--threads` to `$SLURM_CPUS_PER_TASK` when set. Both session examples request `--mem=16G` for the node. This is host RAM. The Slurm wall time covers the session, while `--timeout 300` covers one reply including initial loading. See [Slurm resource options](https://slurm.schedmd.com/srun.html).
2. Run the [isolated worker check](local.md#optional-linux-worker-check) and [synthetic rehearsal](handoff.md#run-offline-checks) on the intended partition. If isolation fails, keep publication disabled. For a persistence check, save an invented request and verify it can be reopened after the allocation ends.
3. Record the job ID before leaving. Use `/quit` for Llama and `exit` for the allocated shell. With the recorded ID in `job_id`, inspect [Slurm accounting](https://slurm.schedmd.com/sacct.html) using `sacct -j "$job_id" --format=JobID,Partition,AllocCPUS,Elapsed,MaxRSS,State,ExitCode`. Use the step rows, where available, to tune the next request.
