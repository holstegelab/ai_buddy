# ai_buddy

**Ask a question about a VCF and get a command that you check and run yourself.**
ai_buddy looks in your [SNPs_buddy](https://github.com/holstegelab/SNPs_buddy) folder, picks the script
that fits, asks what it still needs to know and shows one command to paste on Spider.
It never starts a job and never reads genotypes.

## Install once

You need Linux with Git and conda. Put the two folders next to each other.

```bash
git clone https://github.com/holstegelab/ai_buddy.git
git clone https://github.com/holstegelab/SNPs_buddy.git
cd ai_buddy
conda env create -f environment.yml
conda env create -f ../SNPs_buddy/envs/snp_buddies.yaml
```

The first environment is for ai_buddy. The second runs the commands that it shows.
The first one takes a few minutes and about 1.5 GB of disk space, measured on a test machine and not yet on Spider.
Already have the `ai_buddy` environment? Activate it and run `pip install --no-deps -e .` in this folder once
to get the short command. Until then, `python -m ai_buddy` in this folder does the same.

## Ask

```bash
conda activate ai_buddy
ai_buddy "extract variants in APP"
ai_buddy "What percentage of samples have low depth at each site?"
```

For the first question, check the settings and press Enter. For the second, answer `yes`, `10`, `no` and `all`,
and then give your VCF. The Tab key completes a file name. If a question is unclear, answer "I don't know" to get
an explanation. The quotes around your question may be left out.

| To do this | Type |
|---|---|
| See which scripts there are | `ai_buddy scripts` |
| Give your VCF along with the question | `ai_buddy "low depth per site" --vcf my.vcf.gz` |
| Also see what the README says, job limits and checks | Add `--details` |
| See the common options, or all of them | `ai_buddy --help` or `ai_buddy --help-all` |
| Test ai_buddy on your SNPs_buddy folder, after a `git pull` there | `ai_buddy check` |
| See what Claude has cost you | `ai_buddy costs` |

## Before you run the command

- **Every command says `NOT REVIEWED`.** The settings fit the script, but nobody checked that it answers your question.
  Read the warnings above the command, try a small file first and compare the result with what you expect.
- Run the command in an empty folder of your own.
- If ai_buddy says that GitHub has newer scripts, run the `git pull` command that it shows.

## Privacy and costs

Keep sample names, paths and other personal details out of your question.
Without `--llama`, ai_buddy uses no AI model, sends nothing about your question and costs nothing.

> [!IMPORTANT]
> **With `--llama`, a new script can cost money.** If no script fits and there is no GPU, ai_buddy can ask Claude to
> write one when the API key and [shared budget](docs/setup.md#shared-claude-budget) are configured.
> It sends a filtered summary of your question. The filter can miss names.
> Add `--writer off` to prevent this. Read [what Claude receives](docs/using.md#what-claude-receives) first.

## More

- [Using ai_buddy](docs/using.md): the guided questions, other scripts, new scripts and reading the result
- [Setting up models](docs/setup.md): CPU and GPU sessions, model files, exit codes and tests
- [Design decisions](PLAN.md) and [rules for contributors](AGENTS.md)

Not yet tried on Spider: a real local model and the GPU. See the [open checks](PLAN.md#before-live-use).
