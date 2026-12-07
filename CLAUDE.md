# Mizan

A Telegram-based AI health and weight-loss coach: users send a photo, voice note or one word; the app logs it, schedules short check-ins, adapts calorie targets weekly, and sends charts.

## Source of truth
- Product: [docs/FEATURE_SPEC.md](docs/FEATURE_SPEC.md)
- Engineering: [docs/MASTER_PROMPT.md](docs/MASTER_PROMPT.md)
- Decisions (overrides the master prompt where they differ): [docs/DECISIONS.md](docs/DECISIONS.md)

If FEATURE_SPEC and MASTER_PROMPT conflict, stop and ask the owner.

## Non-negotiables
1. **Effortless.** One photo, one voice note or one word is enough to log something. Never ask the user to convert units.
2. **Short messages.** Log confirmation = 1 line. Scheduler question = 1 sentence. Wrap-up = 40–60 words. Weekly report < 300 words + chart. Voice < 30 s. Enforce in prompt AND code.
3. **Visual first.** Numbers and comparisons go in charts or tables.
4. **Language.** Code, docs, prompts, logs in English. User-facing text in the user's language (`en`, `fa`, `mixed`).
5. **The database is the memory.** LLM calls are stateless; context is built from the DB every time.
6. **Multi-user from day one.** Every table and query is scoped by `user_id`; RLS on every table.
7. **Safety.** Never below the calorie floor or past the deficit cap; no diagnoses; suggest a doctor for conditions or medications.
8. **Cheap.** Haiku by default; Sonnet only for weekly analysis. Log tokens and USD for every call.

## Architecture rules
- Agents (LLM calls) never touch the DB or each other. The orchestrator validates JSON contracts, does all reads/writes, all unit conversion and all arithmetic.
- LLM output is validated against its pydantic contract → retry once with the error → fall back to a short clarifying question.
- Prompt text lives only in `/prompts` (`master.md` + module + task + DB context). Never hard-code prompt text in Python.
- `app/core/` and `app/contracts/` are pure: no I/O, no network, no DB, no clock reads (pass `now` in). Side effects live only in `app/db/` and `app/services/`.
- Storage is always metric (g, ml, kg, cm, kcal); keep the user's words in `raw_input`.
- Database access only through `app/db/` and always inside `Database.user_scope(user_id)`: RLS (D-015) limits each transaction to that user. `asyncpg` is used only in `app/db/database.py` and `app/db/migrate.py`.
- Telegram handlers stay thin: `app/telegram/bot.py` translates to `Conversation` (no Telegram types), which holds the logic.

## Commands
| Command | What it does |
| --- | --- |
| `make install` | `uv sync`: Python 3.12 + locked dependencies |
| `make dev` | Run the web app locally with reload (`create_app` factory) |
| `make bot` | Run the Telegram bot locally (polling) |
| `make db-up` / `make db-down` | Start / stop the local Docker Postgres |
| `make test` | All tests incl. database tests (starts Docker Postgres; no paid API calls) |
| `make check` | All gates as CI runs them: format check, lint, pyright, pytest |
| `make eval` | Golden-message evals against real LLMs (costs money) |
| `make migrate` | Apply SQL migrations to `DATABASE_URL`, set the app role's password |
| `make deploy` | Deploy to Railway (Phase 6) |

Use `uv run <cmd>` for anything else. Never `pip install`, never bare `python`, never hand-edit `uv.lock`.

## Code style
- Python 3.12, ruff (format + lint), **pyright strict** (see D-003), pydantic v2, async for anything touching I/O.
- Annotate every signature; no bare `Any`. Descriptive names (`device_type`, not `dt`).
- Config only through `app/config.py` (`pydantic-settings`); never read `os.environ` elsewhere.
- Raise typed exceptions from `app/errors.py`. Don't catch-and-swallow.
- Log with structlog (`app/log.py`), never `print()`.
- FastAPI: thin routes, explicit `response_model`, shared resources via `Depends`, no module-level globals.
- Comment the non-obvious in plain language: the owner reads this code.

## Rules
- **Never commit secrets.** Secrets live in env vars / a local `.env` (git-ignored). `env.example` documents names only.
- Never commit or push unless the owner asks.
- Ask before adding any dependency or paid service, changing the stack, or changing a confirmed decision.
- Every change to a contract updates its tests.
- Log every architecture decision in `docs/DECISIONS.md`.
- Check official docs (Telegram, Anthropic, Supabase, OpenAI, USDA) before using an API; never invent API details.
- Work one phase at a time; end each with `make check` green, a `qa-reviewer` review, a short report, and a stop for approval.

## Build-time helpers
- Subagents in `.claude/agents/`: `architect`, `db-engineer`, `backend-engineer`, `prompt-engineer`, `nutrition-specialist`, `qa-reviewer`.
- Delegation includes: goal, files in scope, contracts touched, acceptance tests, "done means". Subagents return: files changed, tests run + results, open questions, risks.
- Skills in `.claude/skills/`: `add-telegram-command`, `add-migration`, `write-task-prompt`, `nutrition-estimate`, `render-chart`, `run-evals`.
