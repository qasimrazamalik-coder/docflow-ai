# Contributing

## Development setup

See the Quick start in the [README](README.md). Backend tests: `cd backend && pytest -q`. Frontend type check and build: `cd frontend && npm run build`.

## Guidelines

- **Branches:** `feat/...`, `fix/...`, `docs/...`, opened as pull requests against `main`. CI must pass.
- **Commits:** [Conventional Commits](https://www.conventionalcommits.org/), for example `feat(qa): scope questions to selected documents`.
- **Tests:** new behaviour needs a test. Tests must run offline: use the `local` provider or the fake provider in `tests/test_router.py`, never a real API key.
- **AI calls:** always go through `AIRouter.run` with a `local_fn` fallback. Never call a provider directly from a route or step, so that cost tracking, caching and budgets apply everywhere.
- **Structured output:** define a Pydantic model in `schemas.py` and pass it as `schema=`. Do not parse free text.
- **Data access:** every query on user data must filter by `owner`.
- **Secrets:** never commit keys, `.env` files or real customer documents. Sample files must be fictional.
- **Style:** Python is typed and formatted with `ruff format`; TypeScript runs in strict mode.

## Adding a workflow step

1. Add the step name to `STEPS` in `pipeline.py` and a label in `STEP_LABELS` in `App.tsx`.
2. Write a `do_<step>()` function that returns a one-line detail string.
3. Register it with `tracker.step(...)` in order.
4. Add or extend a test in `tests/test_api.py`.
