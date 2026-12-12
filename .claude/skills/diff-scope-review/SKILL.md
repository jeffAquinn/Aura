---
name: diff-scope-review
description: Checks a diff against the exact list of files a ticket approved and looks for obvious secrets in its added lines. Use at Review, on the diff that passed Verify, before judging what the change does.
---

# Diff scope review

Claude Code version of Aura's `diff_scope_review` skill (v1.2.0): loop stage 6, Review (`docs/workflow-loop.md`). It reads the diff as text. It doesn't open the files, run anything or change anything.

## Steps

1. **Take the approved scope** as exact relative file paths, 100 at most: no absolute path, no `..`, no duplicates. With no scope there is nothing to check against: stop and ask for it. A diff over 64,000 characters isn't reviewed: ask for it in parts.
2. **List the files the diff changes** from its `---` and `+++` headers. A diff with no file headers isn't reviewed.
3. **Compare.** Any changed file that isn't in the scope is a failure. Name each one, and stop there: Aura's skill reports the scope failure before it looks for secrets.
4. **Look for secrets in the added lines only** (lines starting with `+`, not the `+++` header):
   - a private key block (`-----BEGIN … PRIVATE KEY-----`);
   - a GitHub token (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` followed by 20 or more letters and digits, or `github_pat_…`);
   - a Slack token (`xoxa-`, `xoxb-`, `xoxp-`, `xoxr-`, `xoxs-`), a Tavily key (`tvly-`), an AWS access key (`AKIA…`), a GitLab token (`glpat-`) or an `sk-…` API key;
   - a `Bearer` token of 16 or more characters;
   - a value of 12 or more characters assigned (`=` or `:`) to `api_key` (or `api key`), `access_token`, `auth_token`, `token`, `password`, `secret`, `private_key`, `aws_secret` or `gh_token`, unless the value is a placeholder (it holds `example`, `sample`, `test`, `dummy`, `fake`, `placeholder`, `changeme`, `replace` or `your` as a word of its own, or `<` or `...`) or, unquoted, reads as code: a call or index (`get_key(…)`), a snake_case name, or a dotted name with no digit (`settings.api_key`).
5. **Report each finding by file, line and kind.** Never quote the value.
6. **Say when no verification evidence came with the diff.** That is a warning, not a failure.

## Output

```
Scope: in scope | outside: <files>
Secrets: none | <path>:<line>: <kind>
Warnings: <no verification evidence, …>
```

A diff with a secret in it fails, whatever its scope.
