The following protection must be configured on `main` in GitHub repository settings:
- pull request required for changes
- at least one approval
- required CI status checks:
  - `Fast checks` (`.github/workflows/ci.yml`)
  - `Dependency and secret checks` (`.github/workflows/security.yml`)
  - `SQL-agent risk review` (`.github/workflows/pr-review.yml`)
- stale approvals dismissed after new commits
- conversations resolved before merge
- force pushes disabled
- branch deletion disabled
- direct pushes restricted
- required branch up to date before merge, if CI cost is acceptable

Entire trail gates are an additional requirement for review on `et/clientrescue/sql-agent`. They do not replace these GitHub protections. GitHub `main` must remain blocked by branch protection until the pull request, approval, conversation, and required-check rules above pass.

Verification: repository maintainers must verify these GitHub settings, and the corresponding Entire trail gates, at each release and after repository admin or workflow changes.
