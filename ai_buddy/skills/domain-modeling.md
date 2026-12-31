---
name: domain-modeling
source: https://github.com/mattpocock/skills/blob/558baad362af1352fb24c7998d758ba15ed8d581/skills/engineering/domain-modeling/SKILL.md
license: MIT, see LICENSE-mattpocock
changes: shortened, the remaining text is unchanged
---

### Sharpen fuzzy language

When the user uses vague or overloaded terms, propose a precise canonical term. "You're saying 'account': do you mean the Customer or the User? Those are different things."

### Qualify generic nouns

When a generic noun (action, event, status, type) would mean two things in one context, **qualify** it with the concept that owns it: **Message Action**, not **Action**. Across contexts, leave it bare: the context already **qualifies** it.

### Discuss concrete scenarios

When domain relationships are being discussed, stress-test them with specific scenarios. Invent scenarios that probe edge cases and force the user to be precise about the boundaries between concepts.
