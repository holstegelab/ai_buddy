# Using ai_buddy

For lab members who ask questions. Setting up a local model is in [another guide](setup.md).

[Your question](#your-question) · [Low depth](#low-depth) · [Allele frequencies](#cohort-allele-frequencies) ·
[Carriers](#carrier-counts) · [Other scripts](#other-scripts) · [New scripts](#new-scripts) · [The Spider job](#the-spider-job)

## Your question

Two questions are guided, with extra checks: [low depth](#low-depth) and [allele frequencies per group](#cohort-allele-frequencies).
For everything else, ai_buddy looks for a fitting [script](#other-scripts) in SNPs_buddy. A script is offered as the answer
only if two words of its name or title are in your question. Otherwise ai_buddy says that no script fits well and lists
the closest ones. The quotes around a question may be left out.

**Paths.** A file in the current folder can be given by its name, and `~` works. ai_buddy shows the full path that
it uses. A path that is not on this machine gets a "Check this" line, because a typing mistake looks the same.
A result is refused if it has the path or name of a file that the script reads, or if the file is already there.
It always uses the scripts in your SNPs_buddy folder as they are now, so every command says `NOT REVIEWED`.

If a script gets a setting that the guided questions do not ask about, it is named below the command. If a script no
longer has the settings that they fill in, ai_buddy reads it like any other script.

Only your explicit choices determine the command, also when Llama is on.
The warnings that can change a conclusion stand above the command, and the result columns below it.
Add `--details` for job limits and conda setup. For low depth and allele frequencies it also gives the script version,
every assumption, a worked example and commands to check the first rows.
With `--task`, you confirm the whole calculation below.

The assistant stops when your words contradict your options. It also names
words and numbers that the calculation does not apply. At a prompt you can
answer `yes` to continue without them. With `--non-interactive` it returns 3
and prepares nothing. Words that only describe your data, such as "exome", are
not named. Another ordinary word can still be named, in which case answer `yes`,
rephrase, or leave the question out and use only the options. The same checks
run when you choose one of the two guided scripts with `--script`.

| If you ask for | Check |
|---|---|
| Depth from `INFO/DP` | That is a site value. Both calculations use per-sample `FORMAT/DP`. |
| Depth at or below 10 | `--threshold 10` counts only depths below 10. The cohort option `--min-dp 30` includes 30. |
| Cases only, a region or PASS records | No calculation selects these. Filter your input first. |

### Low depth

ai_buddy asks three questions and then for your VCF. Each question says which answer the existing script supports. This table shows them with the option that answers each one.

| Option | Meaning |
|---|---|
| `--task low-depth` | Count and percentage per VCF record, across the whole file, with no other filters or sample subsets |
| `--threshold 10` | Count depths strictly below this number of reads. It becomes `min_dp` of the script. |
| `--missing ignore` | Leave missing depths out of the low count. `low` counts them as low. At the prompt you answer `no` or `yes`. |
| `--denominator all` | Divide by all samples. `observed` divides by samples with a reported depth. |
| `--empty NA` | With `observed`, what to report if every depth is missing. `skip` omits the row, `zero` reports 0%. |
| `--vcf demo.vcf` | Your VCF, ending in `.vcf` or `.vcf.gz`. At the prompt, Enter leaves a placeholder in the command. |

The [workflow](https://github.com/holstegelab/SNPs_buddy/blob/main/low_dp_counts.smk)
divides by all samples and reports 0.00% when every depth is missing. It
ignores genotype and quality flags, so a missing genotype with depth 0 counts
as low. Two records at one position give two rows. For the invented depths
`8, 10, .` at `chr1` position 101, expect this row in
`demo.low_dp_counts.tsv`. A threshold other than 10 becomes part of the name, such as
`demo.low_dp_counts.dp_lt_20.tsv`. The columns have no header and give the contig,
1-based position, low count and percentage.

```text
chr1	101	1	33.33%
```

Run the displayed command in an empty folder of your own, on the machine that
has your VCF. It follows the cluster example in the
[SNPs_buddy README](https://github.com/holstegelab/SNPs_buddy/blob/main/README.md).

- Snakemake sends one job to Slurm and waits for it, so keep the terminal open.
  Its first run in a folder also builds the conda environment.
- Add `--dry-run` to see the planned steps first.
- The output uses the name before the first dot. Use a folder for each run,
  because `demo.vcf` and `demo.filtered.vcf` both give
  `demo.low_dp_counts.tsv`.
- If the path has spaces or special characters, the command first makes a link with a safe name.

The guided questions always use the whole file. To set `region`, use
`--script low_dp_counts.smk`. The workflow then writes a compressed copy and an index beside the input.

### Cohort allele frequencies

```bash
ai_buddy --task cohort-af --vcf '/example/demo.vcf' \
  --cohort 'Cases=/example/a.tsv' --cohort 'Controls=/example/b.tsv' \
  --sample-column 2 --header yes --min-dp 30 --non-interactive
```

Replace the example paths before using the displayed command. You do not
need to know the column. Without `--sample-column` and `--header` the
program reads your sample lists and the VCF header, shows each column with
its first rows and counts the IDs that are also in the VCF. Press Enter to
accept the suggested column, or type its number or name. The program works
out whether there is a header by itself, and stops when it can read the VCF
and a group has no ID in it. The answer "I don't know" explains any question.

This lookup is ordinary code on your machine. It never reads genotypes,
and the example rows appear only on your screen. No model receives them
and they are not saved. With `--non-interactive` only counts are printed.
If the files are not on this machine, the program asks for the number.
Run it in an empty folder of your own, because it overwrites `cohort_af.tsv`.

- Give one `--cohort NAME=PATH` per group. Use distinct
  labels starting with a letter or digit. Letters, digits, dot, dash
  and underscore are allowed. Avoid `_vs_` and a trailing `_vs` because
  the script combines labels in pairwise column names.
- Use tab-separated sample lists with the same ID column and header
  setting (`yes` or `no`). The names must match VCF sample names
  after removing surrounding whitespace. Duplicate
  entries in one list and names absent from the VCF are ignored.
  At least one name per group must match. Check for overlap between groups
  and keep warnings private because they can include sample IDs.
- Start with a filtered VCF. The script ignores the FILTER column.
  A genotype must be fully called. With `--min-dp 30`, each record needs
  FORMAT/DP and a sample needs at least 30 reads. A missing or lower DP
  makes the call unusable. Set `--min-dp 0` to ignore DP.
- Expect one row per single-character REF and ALT pair, including
  single-character non-base symbols. The table gives contig, 1-based
  position, a constructed `snp_id` (`chrom_pos_ref_alt`), REF and ALT.
  Each group gets AF as a fraction
  and missingness as a percentage. Each pair gets an allele odds ratio
  and a two-sided Fisher p-value. Undefined values use `NA`.
- At a two-ALT site with passing calls `1/2` and `2|2` plus one partial
  call `0/.`, expect first-ALT AF 1/4 and second-ALT AF 3/4. Both rows
  have 33.33% missingness. Other alleles stay in the denominator.

**Two limitations need manual review.** The tests check that the current script still has them.

- Check allele indices against each record's ALT list. At a one-ALT
  site, `0/2` is invalid. The script can count it as two called alleles
  and no ALT copies. If it is the only call, AF and missingness both
  appear to be zero. Do not interpret affected rows.
- Recalculate very small two-sided Fisher p-values independently. For
  ALT and other allele counts of `40, 0` versus `0, 40`, only the two
  extreme tables qualify. The exact value is about `1.86e-23`. The
  script's tolerance lets other tables contribute and gives
  about `1.83e-15`.

The script scans the whole VCF. Even for TSV-only output, it stores
plot points for up to `n × (n − 1) / 2` pairs per row. Ten cohorts and
a million rows can mean 45 million points. Check for a successful exit
before using the TSV. A late failure can leave a partial table.
Plotting and custom missing-value labels require manual inspection.

### Carrier counts

SNPs_buddy has no script that counts the carriers of each alternate allele. A question with "carriers" or "carry"
says so at once and returns exit code 4. Allele frequencies are not the same, because a sample with `1/1` gives two
copies to a frequency and one carrier to a count. With a local model or Claude, ai_buddy continues with a
[new script](#new-scripts) that starts from this definition: count each sample once per alternate allele, use
complete diploid genotypes, and leave out missing and partly missing ones. The definition is only right if every
sample has two copies, so not for Y, MT, or X in males.

## Other scripts

`ai_buddy scripts` lists all scripts with their settings. Add `--search "low_dp"` to show only scripts with that text.

Each question starts with a fresh look at the SNPs_buddy folder, so a new
script can be used as soon as `git pull` or a colleague puts it there.
Files up to one folder deep are included. The assistant never runs a script.

| It reads | From |
|---|---|
| What the script does | Its README section, or the text at the top of the file |
| Settings of a Snakemake workflow | `config` in the code, also when a function in a file next to it reads the setting. A setting that the code ignores is left out. |
| Settings of a Python program | `argparse` in the code, with types, choices, defaults and help |
| Which settings are needed | `argparse`, or `Required config` in the README |
| Spider resources | The rules, if each has `n`, `mem_mb`, `partition` and `time_min`. Otherwise the [Spider job](#the-spider-job) defaults. |

It compares your words with this text. With a local model, the model picks from
the same list. Then you see all settings. Press Enter to accept them, type
`name=value` to change one, `name+=value` to add to a list, a number for another script, or `no`. A misspelled
setting, a wrong type or a relative path is refused. To repeat a command
without prompts, run

```bash
ai_buddy "extract variants in APP" --script Extract_SNPs.smk \
  --set gene=APP --non-interactive
```

The command says `NOT REVIEWED`. The settings match the script, but nobody
checked that the script answers your question. For an R or shell script, or a program
with subcommands, `click` or plain `sys.argv`, you get the example from the README instead.

If GitHub has newer scripts than your folder, the assistant prints the
`git pull` command. It sends nothing about you or your question to check this,
and it stays silent without a connection.

Reading code has limits. Settings from unusual code can be missed, and a program can
refuse a combination that the assistant accepts. If your question names a depth or you give an option that the
script does not use, the assistant says so.

**For script authors.** A `##` section in the README that links the script and lists
`Required config`, `Optional config` and `Outputs` gives the best questions and text.

## New scripts

When no SNPs_buddy script fits, or you answer no to each, the assistant prepares one. You answer questions.
The rest happens by itself and usually takes several minutes.

```bash
ai_buddy --llama gpu --vcf '/example/demo.vcf' \
  "What percentage of genotypes is missing for each sample?"
```

| Agent | Its one job |
|---|---|
| Asks | Finds the open choices that change the numbers and suggests an answer for each. Press Enter to accept. |
| Designs | Writes the rules, settings, columns and a tiny invented example with its result |
| Checks the biology | First calculates that example without seeing the designer's answer and adds a harder one. Later reads the finished script. |
| Writes | Writes one Python file that needs no extra packages |
| Checks the code | Compares the script with every rule, separately from the biology check |

Each agent starts with an empty context, its own instructions and its own [skills](setup.md#skills). Between
writing and checking, the script runs on both invented examples in a sandbox
without network or lab files. A wrong table goes back to the writer, at most
twice. If the agents still disagree, you get the reason and no script.

**The result is not reviewed by a person.** The assistant prints the rules, the
assumptions, what to watch for, and a job file with your paths and settings. Everything is
kept in a private folder under `~/ai_buddy_scripts/`: the script, `about.md`, both
examples, `log.tsv` with every step, and `sent_to_claude.txt` if Claude was used. A folder
that starts with `unfinished` holds an attempt that stopped, with the reason.

The job runs the script inside `bwrap`. It can read your files, but it can only write in
its own folder and has no network.

Nothing is published. Ask a bioinformatician before you rely on it, and suggest it for
SNPs_buddy if others need it.

### Who writes

| `--writer` | What happens |
|---|---|
| `auto` (default) | The local model on a GPU. Without a GPU, Claude if `ANTHROPIC_API_KEY` is loaded. Otherwise no script. |
| `local` | Always the local model. Slow on a CPU. |
| `claude` | Claude, including on a GPU node, subject to the shared budget |
| `off` | Only scripts in the SNPs_buddy folder |

You always need `--llama cpu` or `--llama gpu`, because the first agent runs locally.

### What Claude receives

- Your question is read by the local model only. Claude gets the summary that model wrote and
  your answers, after a filter replaced paths, file names, email addresses, dates,
  long numbers and codes that look like sample names. The summary can repeat your words.
- The exact text is shown first, and you have ten seconds to press Ctrl-C. With `--non-interactive`
  there is no pause. If the filter changes an answer, you see the result and can rephrase it.
- No agent opens your files. You give real paths after the agents have finished.
- **The filter cannot recognize everything**, for example a family name or a short code such as
  AD12. Keep names out of the question and your answers. The scientific idea itself does reach Claude. Use `--writer local` when it should not.
- Claude here is `claude-opus-5-6`. Anthropic offers this model only to organizations that allow it to keep requests
  for 30 days. Ask whoever manages the API key whether that is acceptable for your project.
- Each question stops before it passes $5, counting all agents and repeated attempts at the same question. Other
  capitals, punctuation or word order are the same question. The stop includes the highest possible price of the
  next call, so it can come a little early. If a bioinformatician agrees to more, `ai_buddy costs` shows the
  command that allows up to $10.
- A reply that is cut off or does not have the agreed form is charged and not repeated. The message names the reason.
- Your personal limit defaults to $20 per UTC month. Set `AI_BUDDY_MONTHLY_USD` to change it, up to $100.
  The lab shares at most $100 per UTC month. Each call reserves its maximum cost plus a margin against
  both limits. Your request history stays in `~/.ai_buddy/`. The lab ledger records anonymous holds.
  If [the shared budget](setup.md#shared-claude-budget) is unavailable, Claude stops before token counting.
  Existing scripts and `--writer local` remain available.
- A failed call is never repeated by itself. If its cost stays unknown, that question is blocked until you look
  up the charge in the Claude Console and record it. `ai_buddy costs` shows what you spent per month and per
  question, names such a call and gives the command, for example `ai_buddy costs --charged 7 0` for call 7 and no charge.

### Share the result

FAIR means [findable, accessible, interoperable and reusable](https://doi.org/10.1038/sdata.2016.18).
It does not mean public. The job writes two files next to the table.

- `<name>.metadata.json` describes the table as a Frictionless Data Package. It holds the columns, units, genome
  build, settings, versions and checksums. Your answers and input paths are left out, and its text goes through the same
  filter as a request to Claude. **Read all of it before you share it.** The filter can miss a name, and column names and
  setting values are not filtered.
- `<name>.provenance.json` holds your local paths and the command inside `bwrap`. Keep it private.

Neither file goes to Claude. The table keeps the access rules of the cohort.
What the program checks and what you still have to add is in [How new scripts are made](setup.md#how-new-scripts-are-made).

## The Spider job

Every command starts one Slurm job. Workflows use `snakemake --cluster`, scripts use
`sbatch --wrap` and new scripts come with a saved job file. Nothing is submitted for you.

| Command | Default | Reason |
|---|---|---|
| Low depth, new scripts | `normal`, 2 cores (16 GB), 12 hours | They read the file once, line by line. |
| Cohort frequencies, other scripts | `normal`, 4 cores (32 GB), 24 hours | It keeps plot points in memory. |

A script gets the same default whether a guided question or `--script` chose it.

These are cautious starting points, not measurements. A job ends when it is done, so a long
limit costs little beyond a possible wait. Change them with `--cores`, `--time` and
`--partition`. Spider gives [8 GB of memory per core](https://doc.spider.surfsara.nl/en/latest/Pages/compute_on_spider.html),
so ask for more cores to get more memory. For a quick test use
`--partition short`, which allows 12 hours and 8 cores.
