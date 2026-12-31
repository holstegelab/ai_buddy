---
name: prove-it-works
source: https://github.com/PickleBoxer/pstack/blob/01a302959b3b1645687ed8692d24945daf7b031a/skills/principle-prove-it-works/SKILL.md
license: MIT, see LICENSE-pstack
changes: shortened, the remaining text is unchanged
---

Verify every task output by checking the real thing directly. Do not infer from proxies, self-reports, or "it compiles."

**Why:** Unverified work has unknown correctness. Indirect verification (file mtimes, output freshness, agent self-reports, cached screenshots) feels cheaper than direct observation. Acting on a wrong inference costs far more than checking the source.

Check the real thing, not a proxy:

- Read the actual value, not a cached or derived representation
- When verification fails, suspect the observation method before suspecting the system
