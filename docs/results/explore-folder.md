# Explore the ai_buddy folder

30 December 2026. Read: PLAN.md, README.md, AGENTS.md, the handoff and workshop guides, and most of the user guide. The code was only searched, not reviewed. The tests were not run.

## What it is

ai_buddy is a Python assistant that turns a plain-language question about a VCF file into a command that a lab member checks and runs on Spider. It looks for a fitting script in SNPs_buddy. If none fits, it can have a local model or Claude draft one.

No research data or identifiable data was seen. The file names show code, documentation and tests, and the examples that were read are invented.

## What looks unfinished

| Item | Based on |
|---|---|
| The code is only tested offline, with invented model replies. Real model runs on Spider, the Claude spending limit, GitHub permissions and the reviewer's email are still to be verified. | [PLAN.md, "Before live use"](../../PLAN.md#before-live-use) |
| Automatic script writing was changed on 30 December. Trial questions with known answers, checked by a bioinformatician, are still needed. | [PLAN.md](../../PLAN.md#before-live-use) |
| Nobody has installed and tested `snp_buddies_env` as a whole. | [setup.md](../setup.md#environments) |
| The workshop still needs a check in the room. The worksheet, facilitator notes and checklist it mentions are not in this folder. | [workshop.md](../workshop.md) |

## Suggested work

1. Run the offline tests on a separate copy and explain failures and skips. Many skip without a SNPs_buddy checkout beside this folder.
2. Turn "Before live use" into a Spider checklist with commands and pass criteria.
3. Write invented questions with known answers to judge the new script writer.
4. Review the filter on what is sent to Claude. The guide says it can miss names and short codes.
