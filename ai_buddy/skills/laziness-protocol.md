---
name: laziness-protocol
source: https://github.com/PickleBoxer/pstack/blob/01a302959b3b1645687ed8692d24945daf7b031a/skills/principle-laziness-protocol/SKILL.md
license: MIT, see LICENSE-pstack
changes: shortened, the remaining text is unchanged
---

Aim for the most result with the least code and complexity.

- **Maintain a flat call hierarchy.** Avoid deep call chains. A rich interface that hides substantial work is not a deep call chain. If answering a question requires tracing through more than 3 files or layers, flatten it.
- **Consolidate decisions.** Do not repeat the same choice in several places. Put it behind one source of truth and pass the result as a simple flag.

**The test:** If a human developer would find the code exhausting to maintain, it is a bad solution.
