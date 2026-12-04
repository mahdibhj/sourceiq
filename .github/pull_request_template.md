## What and why

<!-- What does this change do, and what problem does it solve? Link the issue if there is one. -->

## How it was tested

- [ ] Backend tests (`python manage.py test`) — or not applicable
- [ ] Frontend checks (`npx tsc --noEmit && npm run lint && npm test`) — or not applicable
- [ ] E2E (`npm run test:e2e` against the compose stack) — if the user journey changed

## Checklist

- [ ] Every new view declares its permission module (`HasModulePermission`)
- [ ] Anything that reaches a source stays read-only (`run_read_only_query`) and bounded
- [ ] Docs updated where behaviour changed (see `CLAUDE.md` / `CONTRIBUTING.md` for the authoritative docs)
- [ ] No secrets, credentials or real client data in code, tests or fixtures
