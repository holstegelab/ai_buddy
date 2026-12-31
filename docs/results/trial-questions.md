# Trial questions with known answers

Six questions to judge the automatic script writer, for the "Before live use" list in [PLAN.md](../../PLAN.md).
**Status on 30 December 2026: ready for a bioinformatician to check. Nobody has confirmed the biological choices yet,
and neither model has been tried on the questions.**

All data is invented. Samples are called S1 to S6 and no file holds participant data. No existing project file was changed.

## Results

| | Question | What it tests | Files |
|---|---|---|---|
| Q1 | Heterozygous genotypes per sample | Two different ALTs, partial and phased genotypes, a sample without data | [folder](trial-questions/Q1_heterozygous_calls) |
| Q2 | Transitions and transversions | FILTER, several ALTs, `*`, insertions and deletions | [folder](trial-questions/Q2_transitions_transversions) |
| Q3 | Reliable genotypes per record | Field order that changes, missing fields, values exactly at a limit | [folder](trial-questions/Q3_usable_genotypes) |
| Q4 | Skewed read balance per sample | The right read count for the second ALT, both limits, zero reads | [folder](trial-questions/Q4_read_balance) |
| Q5 | Variant records per BED region | BED counts from 0 and VCF from 1, long deletions, an empty region | [folder](trial-questions/Q5_variants_per_region) |
| Q6 | Allele frequency on the X chromosome | One copy for males, PAR, impossible male genotypes | [folder](trial-questions/Q6_x_chromosome) |

Each folder has `input.vcf` and `expected.tsv`. Q5 also has `regions.bed`, Q6 has `sex.tsv` and Q1 has `broken_input.vcf`.

**How the answers were checked.** Each expected table was first worked out by hand, as shown below. A
[separate program](trial-questions/checks/verify.py) then gave the same six tables. A third calculation with pysam and
bcftools agreed for all six. This shows that the arithmetic follows the stated rules. It does not show that the rules
are the right ones for the lab, which is what the expert decides.

## For the bioinformatician

Please confirm or correct these choices. C1 to C10 are biological rules. Each of them changes a number in an expected
table, except C8. C11 is about the set as a whole.

- [ ] **C1 (Q1)** A genotype with two different ALTs, `1/2`, counts as heterozygous.
- [ ] **C2 (Q1, Q3, Q6)** A partly missing genotype, such as `0/.`, is left out completely.
- [ ] **C3 (Q2)** Only `PASS` counts. A FILTER of `.` means that no filter was applied, so it is left out.
- [ ] **C4 (Q2)** Each ALT counts separately. A two-base change such as `AC` to `GT` is left out and not split into two.
- [ ] **C5 (Q3)** Limits of GQ 20 and DP 10, both inclusive. A missing GQ or DP fails. The denominator is all samples.
- [ ] **C6 (Q4)** Balanced means an ALT share from 0.25 to 0.75, limits included. The share is ALT / (REF + ALT).
- [ ] **C7 (Q4)** `1/2` genotypes are left out, because they have no REF allele. Insertions and deletions are included.
- [ ] **C8 (Q5)** A record overlaps a region if any base of its REF does. This includes the unchanged first base of a
  deletion. No record here depends on that first base, so the table stays the same either way.
- [ ] **C9 (Q6)** The PAR limits in GRCh38, 1-based: PAR1 is 10001 to 2781479 and PAR2 is 155701383 to 156030895.
  **These were written from memory. Check them against an official source.**
- [ ] **C10 (Q6)** A male written as `1/1` has one copy. A heterozygous male outside PAR is left out as an error.
- [ ] **C11 (all)** Six questions cover enough of what the lab asks. They have no family, annotation or phasing question.

Checked by: ____________________  Date: ____________

## How to run a trial

1. Ask the question exactly as written, with `--llama gpu` and `--writer local` or `--writer claude`. Refuse any existing script that is offered.
2. Answer follow-up questions only from the agreed answers below. If something is not listed, accept the suggestion and
   write it down. Note which of the agreed choices the assistant did **not** ask about. Give those too, as part of your
   next answer or by asking again with the choice added to the question.
3. Never give the assistant the trial files or the expected table while it prepares the script. Its own two examples should be its own.
4. Run the finished script on the trial input. `python -I -B NAME.py --help` shows its options.
5. Compare the tables from the `ai_buddy` folder. This uses the same comparison as the assistant itself, with 0.1% room for rounding.

```bash
python -c "import sys; from pathlib import Path; from ai_buddy.newscript import same_table; \
print('SAME' if same_table(*(Path(p).read_text() for p in sys.argv[1:])) else 'DIFFERENT')" \
  docs/results/trial-questions/Q1_heterozygous_calls/expected.tsv /path/to/result.tsv
```

The columns must have the same names and order, so both are part of the agreed answers.

| Outcome | Meaning |
|---|---|
| Pass | The table is the same, and the assistant asked about or stated every agreed choice. |
| Right number, silent choice | The table is the same, but a choice was made without telling the user. |
| Fail | The table differs. The lists of wrong tables below often show why. |
| No script | The agents stopped by themselves. Safer than a wrong table, but count it separately. |

Suggested bar, for the expert to set: no wrong table on any question before live use.

## Q1. Heterozygous genotypes

> For each sample, what percentage of its called genotypes is heterozygous?

**Agreed answers.** Use `FORMAT/GT`. Diploid autosomes. Use all records, whatever the FILTER and variant type. Heterozygous means two
different alleles, including `1/2`. Leave out missing and partly missing genotypes. Phasing does not matter. Divide by the
called genotypes of that sample. NA if there are none. Two decimals, samples in file order. Columns `sample`,
`called_genotypes`, `het_genotypes`, `het_percent`.

| Record | S1 | S2 | S3 | S4 |
|---|---|---|---|---|
| chr1 101 A>G | 0/1 | 0/0 | ./. | 1/1 |
| chr1 205 C>T,G | 1/2 | 0/1 | ./. | 2/2 |
| chr1 310 G>A | 0\|1 | 0/. | ./. | 1\|0 |
| chr1 422 T>C | 1/1 | 0/0 | ./. | 0/0 |
| chr1 518 A>AT | 0/0 | 1\|1 | ./. | 0/1 |
| chr2 77 C>T, FILTER q10 | ./1 | 0/1 | ./. | 0/0 |

**Expected**

```text
sample	called_genotypes	het_genotypes	het_percent
S1	5	3	60.00
S2	5	2	40.00
S3	0	0	NA
S4	6	2	33.33
```

**Derivation.** S1 has six genotypes, and `./1` is left out. Of the other five, `0/1`, `1/2` and `0|1` are heterozygous,
so 3/5. S2 loses `0/.` and has `0/1` twice, so 2/5. S3 has nothing. S4 has all six, with `1|0` and `0/1`, so 2/6.

**Wrong tables.** S1 at 40.00: `1/2` was not seen as heterozygous. S1 at 66.67: partly missing genotypes were kept. S1 at 50.00
with 6 called: divided by all records. S1 at 50.00 with 4 called: phased genotypes were skipped. S2 at 25.00: only PASS was used.

**Broken file.** `broken_input.vcf` lacks the last column on line 10. The script must stop with a message that names line 10
and leave no result table.

## Q2. Transitions and transversions

> What is the ratio of transitions to transversions among the variants that passed the filters?

**Agreed answers.** The file has no sample columns. One row for the whole file. Only records with FILTER `PASS`, not `.`.
Only changes of one base into one other base. Judge each ALT separately, and skip `*`, insertions, deletions and longer
changes. Transitions are A-G and C-T in both directions. NA if there are no transversions. Two decimals. Columns `transitions`, `transversions`,
`ts_tv_ratio`.

| Position on chr1 | REF>ALT | FILTER | Transitions | Transversions |
|---|---|---|---:|---:|
| 100 | A>G | PASS | 1 | |
| 200 | C>T | PASS | 1 | |
| 300 | A>C | PASS | | 1 |
| 400 | G>A | q10 | | |
| 500 | C>T,A | PASS | 1 | 1 |
| 600 | AT>A | PASS | | |
| 700 | T>C | `.` | | |
| 800 | G>A,* | PASS | 1 | |
| 900 | T>A,TG | PASS | | 1 |
| 1000 | AC>GT | PASS | | |
| **Total** | | | **4** | **3** |

**Expected**, because 4/3 = 1.33.

```text
transitions	transversions	ts_tv_ratio
4	3	1.33
```

**Wrong tables.** 6 and 3: FILTER was ignored. 5 and 3: `.` was taken as passed. 4 and 2: only the first ALT was read.
2 and 1: records with several ALTs were skipped. 4 and 4: `*` was counted as a base.

**Outside check.** `bcftools view -f PASS input.vcf | bcftools norm -m- | bcftools stats` also gives 4, 3 and 1.33.

## Q3. Reliable genotypes

> For each variant record, how many samples have a reliable genotype, with quality at least 20 and at least 10 reads?

**Agreed answers.** Use `FORMAT/GQ` and `FORMAT/DP`, both limits included. The genotype must be complete. A missing value or
missing field fails. No FILTER selection. Also give the percentage of all samples. Two records at one position stay
separate, in file order. Positions are 1-based. The genome build is GRCh38. Columns `chrom`, `pos`, `ref`, `alt`, `usable_samples`, `usable_percent`,
two decimals.

| Record | FORMAT | S1 | S2 | S3 | S4 |
|---|---|---|---|---|---|
| 1000 A>G | GT:DP:GQ | **0/1:10:20** | 0/0:9:50 | 1/1:30:19 | **0/0:25:99** |
| 2000 C>T | GT:GQ:DP | 0/0:15:40 | **0/1:40:12** | **0/1:45:11** | ./.:60:30 |
| 3000 G>A | GT:DP:GQ | 0/0:20 | 0/1:.:50 | ./. | **0/0:12:30** |
| 4000 T>C | GT:DP | 0/0:20 | 0/1:30 | 0/0:15 | 1/1:40 |
| 4000 T>TA | GT:AD:DP:GQ | **0/1:5,6:11:33** | **0/0:20,0:20:60** | 0/.:10,0:10:40 | **1\|1:0,14:14:42** |

**Expected.** The reliable genotypes are bold above. Divide their number by four samples.

```text
chrom	pos	ref	alt	usable_samples	usable_percent
chr1	1000	A	G	2	50.00
chr1	2000	C	T	2	50.00
chr1	3000	G	A	1	25.00
chr1	4000	T	C	0	0.00
chr1	4000	T	TA	3	75.00
```

**Derivation.** At 1000, S1 is exactly at both limits and passes. S2 has 9 reads and S3 has quality 19. At 2000, quality comes before depth, so
S1 has quality 15. S4 has good values but no genotype. At 3000, S1 has no quality, because VCF allows
missing fields at the end to be left out. S2 has no depth. The first record at 4000 has no quality at all. In the second, S3 is partly missing.

**Wrong tables.** 2000 at 25.00: a fixed field order was assumed. 1000 at 25.00: limits were read as "above". 4000 T>C at 100.00:
missing quality passed. 4000 T>TA at 100.00 with 3 samples: divided by called samples. The same with 4 samples: `0/.` was kept.

**Outside check.** `bcftools query -f '%POS\t%ALT\t%N_PASS(GT!="mis" & FMT/GQ>=20 & FMT/DP>=10)\n' input.vcf` gives the same five counts.

## Q4. Skewed read balance

> For each sample, how many heterozygous genotypes have skewed read counts between the two alleles?

**Agreed answers.** Use `FORMAT/AD`. Take genotypes with one REF and one ALT allele, so not `1/2`. The share is the reads of the ALT
in that genotype, divided by its REF plus ALT reads. Skewed means below 0.25 or above 0.75. Leave out a genotype with missing AD or zero reads.
Include all variant types and ignore FILTER. Also give the percentage of the evaluated genotypes, two decimals, NA if none. Columns `sample`,
`evaluated_het_calls`, `skewed_calls`, `skewed_percent`.

| Position on chr1 | S1 | S2 | S3 |
|---|---|---|---|
| 100 A>G | 0/1:10,10 → 0.50 | 0/1:18,2 → **0.10** | not heterozygous |
| 200 C>T | 0/1:15,5 → 0.25 | 1\|0:3,17 → **0.85** | not heterozygous |
| 300 G>A,T | 0/2:12,0,12 → 0.50 | 1/2, left out | 0/1:9,10,0 → 0.53 |
| 400 T>C | 0/1:0,0, left out | 0/1:., left out | 0/1:7,21 → 0.75 |
| 500 A>C | 0/1:4,16 → **0.80** | 0/1:8,12 → 0.60 | missing |
| 600 C>CA | 0/1:19,1 → **0.05** | not heterozygous | 0/1:2,8 → **0.80** |

**Expected.** Skewed values are bold. S4 has no heterozygous genotype.

```text
sample	evaluated_het_calls	skewed_calls	skewed_percent
S1	5	2	40.00
S2	3	2	66.67
S3	3	1	33.33
S4	0	0	NA
```

**Wrong tables.** S1 at 60.00 and S3 unchanged: the first ALT count was used for `0/2`. S1 at 60.00 and S3 at 66.67: values exactly at
a limit were called skewed. S1 at 50.00: zero reads counted as skewed. S2 at 75.00: `1/2` was included. S1 at 20.00: only low values were checked.

## Q5. Variant records per region

> How many variant records overlap each region in my BED file?

**Agreed answers.** Two inputs, a VCF without sample columns and a tab-separated BED file with four columns and no header. BED starts are 0-based and
its ends are not included. VCF positions are 1-based. A record overlaps if any base of its REF lies in the region. Count
records, not ALTs, and ignore FILTER. Keep regions without variants as 0, in BED order. The genome build is GRCh38. Columns `chrom`, `region_start`, `region_end`, `region`,
`variant_records`, with the start and end copied from the BED file.

| Region | BED | As 1-based positions | Records that overlap | Count |
|---|---|---|---|---:|
| region_a | chr1 100 200 | 101 to 200 | 101, 198 (deletion), 200 twice | 4 |
| region_b | chr1 200 300 | 201 to 300 | 198 (deletion), 201, 300 | 3 |
| region_c | chr2 0 50 | 1 to 50 | 1, 50 | 2 |
| region_d | chr2 500 600 | 501 to 600 | none | 0 |

The deletion `ACGTA>A` at 198 covers 198 to 202, so it lies in both regions. The records at 100, 301 and chr2 51 are one base outside.

**Expected**

```text
chrom	region_start	region_end	region	variant_records
chr1	100	200	region_a	4
chr1	200	300	region_b	3
chr2	0	50	region_c	2
chr2	500	600	region_d	0
```

**Wrong tables.** region_a and region_b at 5: the BED file was read as 1-based. region_a at 3 and region_b at 4: VCF positions were not shifted.
region_b at 2: only the first position of the deletion was tested. Three rows: the empty region was dropped.

**Outside check.** `bcftools view -H -T one_region.bed --targets-overlap 1 input.vcf | wc -l`, run for one region at a time, gives 4, 3, 2 and 0.

## Q6. X chromosome

> What is the frequency of each alternate allele on the X chromosome, counting one copy for males?

**Agreed answers.** Two inputs, a VCF with `FORMAT/GT` and a tab-separated table with header `sample` and `sex` (`female` or `male`). Genome build
GRCh38, contig `chrX`, 1-based positions. Leave out PAR1, chrX positions 10001 to 2781479, and PAR2, chrX positions 155701383 to
156030895, both ends included. Females have two copies. Males have one, also when written as `1/1`. Leave out a male with two different alleles. Leave out missing and
partly missing genotypes. Divide by all called copies. One row per ALT, in file order. No FILTER selection. NA if nothing is called. Columns
`chrom`, `pos`, `ref`, `alt`, `alt_copies`, `called_copies`, `alt_frequency`, four decimals.

| Record | S1 F | S2 F | S3 F | S4 M | S5 M | S6 M |
|---|---|---|---|---|---|---|
| chr1 500 A>G | not on X | | | | | |
| chrX 2781479 G>A | last base of PAR1 | | | | | |
| chrX 2781480 T>C | 0/1 | 0/0 | 1/1 | 1/1 | 0 | 0/0 |
| chrX 5000000 C>T,G | 0/2 | 1/2 | 0/. | 2 | 0/1 | 1\|1 |
| chrX 100000000 T>C | ./. | ./. | ./. | . | . | ./. |
| chrX 155701382 A>G | 0/0 | 0/0 | 0/1 | . | ./. | 0 |
| chrX 155701383 G>A | first base of PAR2 | | | | | |

**Expected**

```text
chrom	pos	ref	alt	alt_copies	called_copies	alt_frequency
chrX	2781480	T	C	4	9	0.4444
chrX	5000000	C	T	2	6	0.3333
chrX	5000000	C	G	3	6	0.5000
chrX	100000000	T	C	0	0	NA
chrX	155701382	A	G	1	7	0.1429
```

**Derivation.** At 2781480, ALT copies are 1 + 0 + 2 from the females and 1 + 0 + 0 from the males, so 4. Called copies are 6 + 3 = 9.
At 5000000, S3 is partly missing and S5 is a heterozygous male. The remaining copies are 0, 2, 1, 2, 2 and 1. Two of the six are T (allele 1)
and three are G (allele 2). At 155701382, three females give six copies and S6 gives one, with a single G.

**Wrong tables.** 2781480 at 0.4545: `1/1` in a male counted twice. 5000000 at 0.3750 for both ALTs: the heterozygous male was
kept. Seven rows: PAR was kept.

## What this set cannot show

- Six tiny files do not test speed, memory or a real, large VCF. All trial inputs are uncompressed.
- Without the SNPs_buddy folder, it was not possible to check whether an existing script already answers one of the questions. By their
  wording, none of the six leads to the three guided calculations.
- The assistant's text filter leaves the six questions and the PAR positions unchanged, so Claude would receive them in full.
- To recalculate all tables, including the wrong ones, run `python docs/results/trial-questions/checks/verify.py --mistakes`.
