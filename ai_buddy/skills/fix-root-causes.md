---
name: fix-root-causes
source: https://github.com/PickleBoxer/pstack/blob/01a302959b3b1645687ed8692d24945daf7b031a/skills/principle-fix-root-causes/SKILL.md
license: MIT, see LICENSE-pstack
changes: shortened, the remaining text is unchanged
---

When debugging, do not fix symptoms. Trace every problem to its root cause and fix it there.

**Why:** Symptom fixes accumulate. Each workaround makes the system harder to reason about, and the real bug remains. Root-cause fixes are slower upfront but reduce total debugging time.

**Pattern:**
- Reproduce first
- Ask "why" until you hit the root cause
- Do not add guards (adding a nil check to silence a crash is a symptom fix)
- If a workaround needs a paragraph-long comment to justify it, the code is wrong (fix the code, not the comment)
- Check for the pattern, not just the instance (grep for the same pattern, fix all instances)
