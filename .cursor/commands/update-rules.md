# /update-rules

Update repository rules only when a repeated agent mistake or a durable workflow decision is evidenced.

1. Inspect the relevant failure, review comment, or repeated workaround.
2. Add the smallest durable rule to `.cursor/rules/` or `AGENTS.md`.
3. Prefer a pointer to canonical code or a Makefile target over copied documentation.
4. Do not add speculative edge cases or duplicate the project style guide.
5. Run `make ci` after the change and describe the evidence that justified the rule.
