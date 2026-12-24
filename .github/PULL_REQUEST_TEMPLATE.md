## Summary
- What changed and why?

## Target Environment
- [ ] `dev` (feature integration)
- [ ] `qa` (promoted from `dev` for testing)
- [ ] `main` / `prod` (promoted from `qa` after verification)

## Verification Checklist
- [ ] Offline smoke tests pass (`python3 -m unittest discover -s tests -v`)
- [ ] Frontend JS check passes (`node --check static/app.js`)
- [ ] Verified in browser (Laptop & Mobile layout, IN / US toggle)
- [ ] No local DB (`data/*.db`), logs, or secrets included
