# Pre-push review, 31 December 2026

## Fixes and verification

The follow-up addressed the findings below. The CLI now checks the final output paths and cohort labels, keeps sample restrictions in scope when a region is selected, and returns status 3 when a named script is declined. Queued Python commands recheck the output when the job starts. Continue using a fresh folder for each run. These checks cannot prevent simultaneous writers racing after the last check.

Hosted calls require the [shared budget](../setup.md#shared-claude-budget). An administrator must verify storage and initialize each UTC month. The concurrency tests use two private ledgers and a single temporary lab ledger. They cover competing reservations, holds after timeouts, reconciliation, month rollover and a balance change during token counting.

The recorded Python minimum remains 3.10. Checksums stream in blocks. The wheel includes agent skills and licences. The tests limit fixture copying to source and supporting text. The catalog reads only the introduction of shell and R files. Gene matching now scales with the size of the catalog, so an unrelated installer no longer changed the winner in the test question.

| Offline check | Result after fixes |
|---|---|
| Standard discovery on Python 3.10 and 3.11 | 135 passed, 3 skipped and 0 failed on each |
| Mocked SDK on Python 3.11 | 2 passed |
| Trial verifier exported from the Git index | All six invented tables matched |
| Wheel built and installed in a temporary directory | Both help commands worked and the skill files matched the sources |
| Staged whitespace check | Passed |

Both installed bubblewrap versions failed to create the network namespace. The three sandbox checks still need a host that supports isolation. The strict `ai_buddy check` treats skips as incomplete. No model inference, paid request or HPC job ran. Live use still requires the checks in [PLAN.md](../../PLAN.md#before-live-use).

## Initial review before fixes

The initial review covered 78 staged files and stopped the first push.

### Original blocking findings

1. **A generated command can overwrite an input.** In [library.py](../../ai_buddy/library.py#L665), the output check compares paths before expanding the home directory and checks for existing files only for absolute paths. In a temporary home I used an invented input and gave its absolute path as the result. The CLI refused it with status 2. Giving the same file as `--set 'output=~/toy.vcf'` printed a command with status 0. The cohort program expands the home directory and opens that output for writing before it reads the records. Even a fresh working directory would not protect this input. Expand paths consistently and check the final command values, including suggestions and guided defaults. Guard relative results in the actual job directory too.
2. **Duplicate cohort labels can silently replace counts.** The [named script checks](../../ai_buddy/__main__.py#L775) read the final lists without applying [check_cohorts](../../ai_buddy/pilot.py#L116). Two invented manifests with the same label passed via repeated `--set cohort=...` and failed via repeated `--cohort`. The current calculation keys its counts by label, so the second group replaces the first. Validate the complete list after merging options and before reading files or printing the command.
3. **Adding a region can drop a sample restriction.** In [the scope check](../../ai_buddy/__main__.py#L770), any extra setting bypasses the unused-word check at line 797. In batch mode the named low-depth workflow refused “low depth in cases only” with status 3. Adding a region setting returned 0 and printed a command that still covered all samples. Account only for words explained by the extra option and keep checking the remaining conditions.
4. **An unknown shared balance allows paid generation.** The [CLI](../../ai_buddy/__main__.py#L514) supplies a personal allowance. [ClaudeTeam.reply](../../ai_buddy/agents.py#L254) writes that allowance before checking funds. With an empty temporary ledger, preflight initially returned `balance_unknown`. The team then reached both token counting and generation on a mock client. A personal ledger cannot reserve against other users' outstanding calls. PLAN.md anticipates an external spending limit. AGENTS.md requires a shared reservation and a stop when the balance is unknown. Keep hosted generation disabled until the shared reservation succeeds.

### Other original issues

- [Package settings](../../pyproject.toml#L9) allow Python 3.10, but [the recorder](../../ai_buddy/record.py#L59) uses a checksum API unavailable on that version. Two recorder-related checks failed on 3.10 and passed on 3.11. Require 3.11 or implement the checksum on 3.10.
- The wheel built from the staged files contained no skills. Even `python -m ai_buddy --help` failed when [agents.py](../../ai_buddy/agents.py#L158) loaded the first missing Markdown file. Include skill texts and licences as package data. The documented editable install uses the source tree. Remove generated egg-info from the staged changes and ignore it as recommended in the setup guide.
- [The ignore rule](../../.gitignore#L9) excludes all seven invented trial VCFs. I exported just the staged trial directory and ran its verifier. It stopped with FileNotFoundError on the first input. Include only the reviewed invented fixtures or generate them during setup. Keep the general exclusion for research files.
- Declining a script selected with `--script` returns [None](../../ai_buddy/__main__.py#L728) directly through [ask](../../ai_buddy/__main__.py#L1076). The process reports success without displaying a command. Return an explicit status such as 3.
- [Library test setup](../../tests/test_library.py#L84) copies every sibling entry except Git metadata for each test, including caches and unrelated outputs. The first copy exceeded 400 MB before I interrupted it. The temporary copy was cleaned up. Limit fixtures to current source and supporting text. [Catalog discovery](../../ai_buddy/library.py#L126) also reads a 141 MB installer as a script on this checkout. Read only the introductory text for shell files and avoid binary payloads.
- Several staged review notes include sibling revision IDs and local project paths. Check these against the repository's sharing rules before publishing.

### Checks before fixes

- The staged whitespace check passed.
- I stopped the unmodified discovery run during the large fixture copy. For both completed runs I changed only the library test fixture source in memory to a temporary directory populated from the current sibling source, documentation and configuration files under 2 MB. Other tests used the live sibling as usual. No test assertions or project files were modified.
- Python 3.11 ran 130 tests with 126 passes, one failure and three skips. [The failing assertion](../../tests/test_cli.py#L449) assumes the GPU suggestion is absent. I reproduced both outcomes by changing only whether a temporary models directory existed. Test both branches with an isolated model root. The three sandbox tests skipped because bubblewrap isolation was unavailable. The two additional mocked SDK tests passed.
- Python 3.10 ran 130 tests with 124 passes, two failures, one error and three skips. The extra failure and error affected the recorder checks.
- The CLI reproductions used invented inputs and blocked subprocess launches. No generated analysis command was submitted. No live model, paid API call or HPC runtime was tested.
