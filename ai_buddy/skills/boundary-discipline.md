---
name: boundary-discipline
source: https://github.com/PickleBoxer/pstack/blob/01a302959b3b1645687ed8692d24945daf7b031a/skills/principle-boundary-discipline/SKILL.md
license: MIT, see LICENSE-pstack
changes: shortened, the remaining text is unchanged
---

Place validation, type narrowing, and error handling at system boundaries. Trust internal code unconditionally. Business logic lives in pure functions. The shell is thin and mechanical.

- **At boundaries** (CLI args, config files, external APIs, network protocols): validate, return errors, handle defensively.
- **Inside the system:** typed data, error propagation, no re-validation. Trust the types.

- Parse raw data into domain types at the boundary

- No redundant nil checks deep in call chains if the boundary already validated
