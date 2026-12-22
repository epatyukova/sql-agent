GitHub `epatyukova/sql-agent` is the CI backend. Review and merge happen on Entire trails for `et/clientrescue/sql-agent`.

Configure GitHub `main` so CI-only pull requests still run the required checks:
- required CI status checks:
  - `Fast checks` (`.github/workflows/ci.yml`)
  - `Dependency and secret checks` (`.github/workflows/security.yml`)
  - `SQL-agent risk review` (`.github/workflows/pr-review.yml`)
- force pushes disabled
- branch deletion disabled
- direct pushes restricted

Do not treat a GitHub approval as the review decision. Merge through the Entire trail after its gates pass.

Verification: repository maintainers must verify these GitHub settings, and the corresponding Entire trail gates, at each release and after repository admin or workflow changes.
