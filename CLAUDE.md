# Project Rules

## Respect the project's Markdown documentation

The following files are authoritative for this project. Always read and follow them before making changes — do not contradict, bypass, or design against what they say:

- `docs/ARCHITECTURE.md`
- `docs/backend/README.md`
- `docs/backend/BACKEND_ARCHITECTURE.md`
- `docs/backend/BACKEND_FUNCTIONALITIES.md`
- `docs/frontend/README.md`
- `docs/frontend/FRONTEND_ARCHITECTURE.md`
- `docs/frontend/FRONTEND_SCREENS.md`

Rules:
- Before implementing or changing a feature, check whether it's already described in one of these docs, and follow that design unless the user explicitly says to deviate.
- If a change conflicts with what's documented, stop and flag the conflict to the user instead of silently overriding the doc.
- If a change makes one of these docs outdated (new architecture, new screen, new backend functionality), update the relevant doc as part of the change.
