# Friday Enterprise CI/CD Pipeline (`dev` → `qa` → `prod`)

This repository uses a split, container-first GitHub Actions pipeline built around **strict branch promotion**, **security scanning**, **immutable Docker artifacts in GHCR**, and **isolated environments**.

## Promotion Flow

```text
feat/* | fix/* | chore/* ──PR──▶ dev ──PR──▶ qa ──PR──▶ main (prod)
                                  │           │             │
                              :dev image  :qa image   :prod, :latest
                              (auto-tag)  (auto-tag)  + vYYYY.MM.DD-#
                                                       GitHub Release
```

- **Enforced by CI (`Branch Promotion Policy`):**
  - PRs into **`main`** must come from **`qa`** (or `hotfix/*`).
  - PRs into **`qa`** must come from **`dev`** (or `main` back-sync).
  - PRs into **`dev`** accept any working branch.
  - Note: On GitHub Free private repos, server-side rulesets & Environment Required reviewers are disabled by GitHub; this CI policy check enforces the flow automatically on every PR.

## Workflows

| Workflow | File | Triggers | Purpose |
| --- | --- | --- | --- |
| **CI** | [.github/workflows/ci.yml](../.github/workflows/ci.yml) | PR & push to `dev`, `qa`, `main` | Branch policy, `ruff`, `compileall`, `node --check`, HTML/CSS checks, `pytest --cov=backend`, live `uvicorn /health` smoke test, PR Docker build validation |
| **Security** | [.github/workflows/security.yml](../.github/workflows/security.yml) | PR, push, weekly Mon 04:00 UTC | Full-history secret scan (`gitleaks`) + Python CVE scan (`pip-audit -r requirements.lock`) |
| **Release & Promote** | [.github/workflows/release.yml](../.github/workflows/release.yml) | Push to `dev`, `qa`, `main`, manual dispatch | Builds immutable `ghcr.io/<owner>/friday:sha-<short>`, runs container `/health` smoke test, scans with Trivy, pushes to GHCR, promotes tag to `:dev` / `:qa` / `:prod` + `:latest`, and creates a GitHub Release on `main` |

## Governance & Reproducibility

- **`Dockerfile` / `.dockerignore`**: Non-root `python:3.12-slim` image with pinned `requirements.lock` and built-in `/health` `HEALTHCHECK`.
- **`docker-compose.yml`**: Isolated local environments with separate ports & SQLite DB volumes:
  - `docker compose --profile dev up --build` → `http://localhost:8001` (`friday-dev.db`)
  - `docker compose --profile qa up --build` → `http://localhost:8002` (`friday-qa.db`)
  - `docker compose --profile prod up --build` → `http://localhost:8000` (`friday-prod.db`)
- **`.github/CODEOWNERS`**: Repository & pipeline ownership.
- **`.github/dependabot.yml`**: Weekly updates for `pip`, `docker`, and `github-actions`, always targeting **`dev`**.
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
