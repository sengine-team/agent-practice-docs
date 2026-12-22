# CI Pipeline Configuration

## Agent Index
- **Kind:** runbook
- **Status:** active

The continuous integration pipeline runs on GitHub Actions. Pull requests
trigger lint, type-check, and test stages. The test suite uses pytest with
parallel execution via pytest-xdist. Coverage is uploaded to codecov.
