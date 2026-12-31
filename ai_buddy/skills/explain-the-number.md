---
name: explain-the-number
source: https://github.com/PickleBoxer/pstack/blob/01a302959b3b1645687ed8692d24945daf7b031a/skills/principle-explain-the-number/SKILL.md
license: MIT, see LICENSE-pstack
changes: shortened, the remaining text is unchanged
---

A measured number is a claim about a system. Before you trust it, report it, or act on it, find what limits it and rule out that it measured something else.

**Why:** A run that went wrong still prints a plausible number. Requests that failed, a cache that skipped the work, code that never ran, a side left on default settings, and run-to-run noise all produce results that look fine. If you cannot say why the number is not twice as good, you do not know what you measured.

**Pattern:**

- **List what else the number could be measuring, and rule out each one with evidence.** The usual suspects are errors, skipped or cached work, an untuned side, noise, and a piece too small to matter end to end.
