# Contributing to Hyperscale Observability Platform

Thank you for your interest in contributing! This document explains how to get started, what to work on, and how we review contributions.

---

## Table of Contents

- [Code of Conduct](#code-of-conduct)
- [How to Contribute](#how-to-contribute)
- [Development Setup](#development-setup)
- [Coding Standards](#coding-standards)
- [Testing Requirements](#testing-requirements)
- [Commit Messages](#commit-messages)
- [Pull Request Process](#pull-request-process)
- [Reporting Issues](#reporting-issues)

---

## Code of Conduct

This project follows the [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md). By participating, you agree to uphold it.

---

## How to Contribute

### Bug reports

Open a [Bug Report issue](.github/ISSUE_TEMPLATE/bug_report.md) with reproduction steps, expected vs. actual behaviour, and environment details.

### Feature requests

Open a [Feature Request issue](.github/ISSUE_TEMPLATE/feature_request.md) with a clear problem statement and proposed solution.

### Code contributions

1. Check for an open issue first — if none exists, open one to discuss your idea before writing code.
2. Fork the repository and create a feature branch from `main`:
   ```bash
   git checkout -b feat/your-feature-name
   ```
3. Implement your changes with tests.
4. Open a Pull Request against `main`.

---

## Development Setup

```bash
# Clone your fork
git clone https://github.com/<your-username>/HyperscaleObservabilityPlatform.git
cd HyperscaleObservabilityPlatform

# Create a virtual environment
python -m venv .venv
source .venv/bin/activate      # macOS / Linux
# .venv\Scripts\activate       # Windows

# Install all dependencies (including dev tools)
pip install -r requirements.txt -r requirements-dev.txt

# Copy environment template
cp .env.example .env
# Fill in values for your local environment

# Start the local stack
docker compose up -d
```

---

## Coding Standards

- **Formatter / linter:** [`ruff`](https://github.com/astral-sh/ruff)
  ```bash
  ruff check src/ tests/
  ruff format src/ tests/
  ```
- **Type checking:** [`mypy`](https://mypy.readthedocs.io/)
  ```bash
  mypy src/ --ignore-missing-imports
  ```
- **Style:** Follow PEP 8. Use type hints on all public functions.
- **Docstrings:** Google-style docstrings on all public classes and functions.
- **No secrets:** Never commit credentials, `.env` files, keys, or certificates.

---

## Testing Requirements

All PRs must:
- Pass existing tests: `pytest tests/unit/ tests/integration/ -m "not requires_azure"`
- Maintain coverage ≥ 80%: `pytest --cov=src --cov-fail-under=80`
- Include new tests for any new feature or bug fix

Run the full local check:

```bash
ruff check src/ tests/
mypy src/ --ignore-missing-imports
pytest tests/unit/ tests/integration/ -m "not requires_azure" \
  --cov=src --cov-report=term-missing --cov-fail-under=80
```

---

## Commit Messages

Use [Conventional Commits](https://www.conventionalcommits.org/) format:

```
<type>(<optional scope>): <short summary>

[optional body]

[optional footer]
```

**Types:**

| Type | When to use |
|------|-------------|
| `feat` | New feature |
| `fix` | Bug fix |
| `docs` | Documentation only |
| `test` | Adding or fixing tests |
| `refactor` | Code change that neither fixes a bug nor adds a feature |
| `perf` | Performance improvement |
| `ci` | CI/CD changes |
| `build` | Build system or dependency changes |
| `chore` | Miscellaneous changes |
| `security` | Security-related changes |

**Examples:**

```
feat(loss-attributor): add multi-hop confidence decay
fix(producer): prevent queue deadlock on flush timeout
docs: update deployment guide for staging env
ci: add secret-scanning workflow
```

---

## Pull Request Process

1. Make sure CI passes (lint, type check, tests).
2. Fill in the [PR template](.github/PULL_REQUEST_TEMPLATE.md) completely.
3. Link to the relevant issue (e.g., `Closes #42`).
4. Request review from at least one maintainer.
5. Address all review comments before merging.
6. PRs are merged by a maintainer using **squash and merge** to keep `main` history clean.

---

## Reporting Issues

- **Security vulnerabilities:** See [SECURITY.md](SECURITY.md) — do NOT open a public issue.
- **Bugs and feature requests:** Use the GitHub issue templates.

---

## Questions?

Open a [Discussion](https://github.com/reyisjones/HyperscaleObservabilityPlatform/discussions) for questions that don't fit an issue.
