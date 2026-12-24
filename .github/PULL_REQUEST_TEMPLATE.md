## Summary
- What changed and why?

## Promotion Path
- [ ] `feat/*` / `fix/*` / `chore/*` → **`dev`**
- [ ] **`dev`** → **`qa`** (verified locally / in DEV)
- [ ] **`qa`** → **`main`** (`prod` release — QA verified)
- [ ] `hotfix/*` → **`main`** (emergency only; back-sync to `qa` & `dev`)

## Verification Checklist
- [ ] Branch Promotion Policy check passes
- [ ] Ruff, compileall, JS syntax, HTML/CSS integrity checks pass
- [ ] `pytest --cov=backend` passes
- [ ] Runtime `/health` smoke test & Docker build pass
- [ ] Security scans (Gitleaks + `pip-audit`) pass
- [ ] No local DB (`data/*.db`), logs, or secrets committed
