# Friday CI/CD Pipeline (`dev` → `qa` → `prod`)

This repository uses a three-environment GitHub promotion flow with automated CI checks and a manual approval gate on **all three environments** (`dev`, `qa`, and `prod`) for now. You can relax `dev` and `qa` to auto-promote later.

## Branch Flow

```text
  dev (daily work & bug fixes)  ──PR──▶  qa (testing)  ──PR──▶  main (prod)
              │                               │                      │
       manual approval                 manual approval        manual approval
         CI + dev                        CI + qa              CI + prod gate
```

- **`dev`**: Your **main working branch**. Do all new features, experiments, and bug fixes here (optionally on short `feat/*` branches merged into `dev`).
- **`qa`**: Verification branch promoted from `dev` when a batch of changes is ready to test.
- **`main` (`prod`)**: Stable production branch promoted from `qa` once verified.

## What Runs Automatically

Every PR and push to `dev`, `qa`, or `main` triggers [pipeline.yml](../.github/workflows/pipeline.yml):

1. **`ci` (Build & Smoke Tests)**
   - Installs `requirements.txt` on Python `3.12`
   - Byte-compiles `backend/` and `tests/` (`compileall`)
   - Validates `static/app.js` with `node --check`
   - Checks HTML tag balance and CSS brace balance
   - Runs offline smoke tests in [test_smoke.py](../tests/test_smoke.py) (charges, indicators, market configs, isolated temp SQLite CRUD, routes, hardcoded-path guard)
   - Uploads a `release.json` metadata artifact
2. **`promote-dev`** (approval-gated on push to `dev`) — GitHub Environment `dev`
3. **`promote-qa`** (approval-gated on push to `qa`) — GitHub Environment `qa`
4. **`promote-prod`** (approval-gated on push to `main`) — GitHub Environment `prod`

## One-Time GitHub Setup

1. **Enable the `workflow` scope on your GitHub token** (required once to push `.github/workflows/pipeline.yml`):
   - Open https://github.com/settings/tokens → edit your token → check **`workflow`** → **Update token**.
2. **Create GitHub Environments** (`Settings → Environments`):
   - `dev` — enable **Required reviewers** and add yourself (`samratchauhan1999`). (Remove later if you want auto-promotion.)
   - `qa` — enable **Required reviewers** and add yourself (`samratchauhan1999`). (Remove later if you want auto-promotion.)
   - `prod` — enable **Required reviewers** and add yourself (`samratchauhan1999`). Optionally restrict deployment branches to `main`.
3. **Protect `main` and `qa`** (optional on GitHub Free private repos, available on public/Pro):
   - Require PRs and require the **`Build & Smoke Tests`** status check to pass before merging.

## Day-to-Day Promotion Commands

```bash
# 1. Always work & fix bugs directly on dev
git checkout dev && git pull
# ... edit, test locally ...
python3 -m unittest discover -s tests -v
node --check static/app.js
git add . && git commit -m "fix: describe your change"
git push origin dev

# 2. When ready to test, promote dev -> qa
gh pr create --base qa --head dev --title "Promote dev to qa"

# 3. After QA looks good, promote qa -> main (prod)
gh pr create --base main --head qa --title "Release qa to prod"
```

## Plugging in Hosting Later

Each `promote-*` job already includes a `# TODO` placeholder right after downloading `dist-meta/release.json`, so adding Render, Railway, Fly.io, or Docker/GHCR deploys later only takes one step per environment.
