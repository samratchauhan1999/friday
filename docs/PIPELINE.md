# Friday Enterprise CI/CD Pipeline (`dev` → `qa` → `prod`)

This repository uses a split, pure-Python (zero Docker) GitHub Actions pipeline built around **strict branch promotion**, **security scanning**, **immutable checksum-verified release artifacts**, and **isolated environments**.

## Promotion Flow

```text
feat/* | fix/* | chore/* ──PR──▶ dev ──PR──▶ qa ──PR──▶ main (prod)
                                  │           │             │
                              artifact    artifact    GitHub Release
                              verified    verified    vYYYY.MM.DD-#
                              (SHA-256)   (SHA-256)   + tarball/sums
```

- **Enforced by CI (`Branch Promotion Policy`):**
  - PRs into **`main`** must come from **`qa`** (or `hotfix/*`).
  - PRs into **`qa`** must come from **`dev`** (or `main` back-sync).
  - PRs into **`dev`** accept any working branch.
  - Note: On GitHub Free private repos, server-side rulesets & Environment Required reviewers are disabled by GitHub; this CI policy check enforces the flow automatically on every PR.

## Workflows

| Workflow | File | Triggers | Purpose |
| --- | --- | --- | --- |
| **CI** | [.github/workflows/ci.yml](../.github/workflows/ci.yml) | PR & push to `dev`, `qa`, `main` | Branch policy, `ruff`, `compileall`, `node --check`, HTML/CSS checks, `python -m pytest --cov=backend`, live `uvicorn /health` smoke test |
| **Security** | [.github/workflows/security.yml](../.github/workflows/security.yml) | PR, push, weekly Mon 04:00 UTC | Full-history secret scan (`gitleaks`) + Python CVE scan (`pip-audit -r requirements.lock --strict`) |
| **Release & Promote** | [.github/workflows/release.yml](../.github/workflows/release.yml) | Push to `dev`, `qa`, `main`, manual dispatch | Builds immutable `friday-<sha>.tar.gz` + `SHA256SUMS.txt` + `release.json`, smoke-tests the **unpacked archive** via `/health`, verifies SHA-256 on `dev`/`qa`/`prod`, and publishes a versioned GitHub Release on `main` |

## Governance & Environment Isolation

- **`FRIDAY_ENV` & `FRIDAY_DB_PATH`**: Run completely isolated local environments without Docker:
  - `FRIDAY_ENV=dev FRIDAY_DB_PATH=data/friday-dev.db python3 -m uvicorn backend.main:app --port 8001`
  - `FRIDAY_ENV=qa FRIDAY_DB_PATH=data/friday-qa.db python3 -m uvicorn backend.main:app --port 8002`
  - `FRIDAY_ENV=prod FRIDAY_DB_PATH=data/friday-prod.db python3 -m uvicorn backend.main:app --port 8000`
- **Pinned dependencies**: `requirements.lock` pins verified, CVE-free direct versions (updated weekly by Dependabot PRs targeting **`dev`**).
- **`.github/CODEOWNERS`**: Repository & pipeline ownership.
- **Safe concurrency**: Only cancels duplicate PR / `dev` runs — never cancels an in-flight `qa` or `prod` release.

## Day-to-Day Commands

```bash
# 1. Work on a branch off dev (or directly on dev)
git checkout dev && git pull
git checkout -b fix/my-change
python3 -m unittest discover -s tests -v
git add . && git commit -m "fix: describe change"
git push -u origin fix/my-change
gh pr create --base dev --head fix/my-change --fill

# 2. Promote dev -> qa (enforced!)
gh pr create --base qa --head dev --title "chore: promote dev to qa"

# 3. Promote qa -> main (enforced!)
gh pr create --base main --head qa --title "release: promote qa to prod"
```
