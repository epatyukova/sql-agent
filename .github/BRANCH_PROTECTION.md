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

Verification: repository maintainers must verify these settings in GitHub at each release and after repository admin or workflow changes.
