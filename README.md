# ai_buddy

Ask a question about a genetic analysis and check whether a reviewed
[SNPs_buddy](https://github.com/holstegelab/SNPs_buddy) script answers it.
**You run the analysis.** The assistant prepares commands for you to inspect.
It never submits jobs or runs a workflow on your files.

| You can ask for | What you get |
|---|---|
| Samples with low depth at each record | A reviewed command |
| Allele frequencies compared between cohorts | A reviewed command |
| Low depth divided by samples with reported depth | A request for a change to the existing script |
| Carriers of each alternate allele | A request for a new script |

When no reviewed script fits, the local assistant writes a short request
without paths or data. An operator can send that request to Claude, which
drafts the code. The draft is tested on invented data and reviewed by a
bioinformatician before anyone relies on it. The `ask` command itself
makes no paid calls.

## Start

Keep a `SNPs_buddy` Git checkout beside this directory, then run

```bash
conda env create -f environment.yml
conda activate ai_buddy
python -m ai_buddy catalog
python -m ai_buddy ask "What percentage of samples have low depth at each site?"
```

For that question, answer `yes`, `10`, `ignore` and `all`. To skip the
questionnaire, give the choices as options.

```bash
python -m ai_buddy ask --task low-depth --threshold 10 \
  --missing ignore --denominator all --vcf '/example/demo.vcf' --non-interactive
```

If your checkout is elsewhere, add `--repo "/path/to/SNPs_buddy"`.
On Spider you can [keep a local Llama model loaded](docs/local.md#optional-local-llama)
for follow-up questions. The questionnaire works without one.

**Read the reply before you copy a command.** If part of your question is
not covered, such as "in AD patients" or "fewer than 20 reads" when you chose 10,
the assistant names it. It asks whether to continue, or stops with exit
code 3 when you use `--non-interactive`. These checks can miss an unusual
phrasing, so compare the printed calculation with what you meant.

## What counts as low depth?

Suppose one record has sample depths (`FORMAT/DP`) of `8`, `10` and `.`.
At **less than 10 reads**, only the first sample counts as low. The
percentage depends on what you do with the missing one.

| Samples in the denominator | Calculation | Percentage |
|---|---:|---:|
| All samples (`--denominator all`) | 1 / 3 | 33.33% |
| Only samples with a reported depth (`observed`) | 1 / 2 | 50.00% |

The reviewed script gives the first answer. For the second, use
`--denominator observed --empty NA --request-change` to preview a request for the missing option.

## Learn more

- [Using the assistant](docs/local.md) covers every option, the cohort and
  carrier rules, Llama on Spider, saving a request and exit codes.
- [Trying a provisional revision](docs/publication.md) is for people who
  received a tested branch that still awaits human review.
- [Operating the handoff](docs/handoff.md) covers sending a request to
  Claude, spending limits, review, publication and rollout checks.
- [Spider workshop](docs/workshop.md) has the rehearsal, timing and answer key.
- [Design decisions](PLAN.md) and [working rules](AGENTS.md) are for contributors.

Before comparing cohorts, read the [two known limitations](docs/local.md#cohort-allele-frequencies)
of the pinned cohort script.

## Test

```bash
python -m unittest discover -s tests -t .
```

The tests use invented data and fake services. Some skip without the
sibling checkout or the sandbox. The [rollout check](docs/handoff.md#run-offline-checks)
allows no skips.
