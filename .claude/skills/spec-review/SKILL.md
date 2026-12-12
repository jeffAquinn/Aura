---
name: spec-review
description: Numbers a spec's requirements and maps each one to the places in the diff that name it, reporting touched or untouched (never met), so a reviewer can check the diff against the spec. Use at Review, with the approved spec or ticket and the diff that passed Verify.
---

# Spec review

Claude Code version of Aura's `spec_review` skill (v1.1.0): loop stage 6, Review (`docs/workflow-loop.md`). It finds where the spec's own names appear in the diff. Whether a requirement is met is the reviewer's call, made by reading those places.

## Steps

1. **Number the requirements** R1, R2, … in the spec's order: every list item, and every other line that says must, should, shall, never or always. Skip headings. Forty at most. A spec over 16,000 characters or a diff over 64,000 isn't reviewed: ask for it in parts.
2. **Collect each requirement's names:** terms in backticks, file paths, and code identifiers (`snake_case`, `camelCase`, `PascalCase`, and capitals such as `API` or `MAX_DIFF`), three characters or longer.
3. **Find each name in the diff's added lines and file paths.** Record up to ten `file:line` places per requirement. A changed file a requirement names outright counts as named even when the diff adds no line to it (a deletion).
4. **Give each requirement one status:**
   - `touched`: a name of its appears in the added lines;
   - `untouched`: it has names, and none appears;
   - `no_names`: it names nothing traceable. Ask for a file, function or term in backticks.
5. **List two more things:**
   - changed files outside the approved scope, when a scope was given;
   - changed files that no requirement names.

## Output

```
# Spec review
<n> requirements, <m> changed files.
- R1 touched: path:line, path:line
- R2 untouched: —
Outside the scope: …
Changed but named by no requirement: …
```

Then read each touched place and say, in your own words, whether the requirement is met. An untouched requirement is a finding until someone shows where it was done.
