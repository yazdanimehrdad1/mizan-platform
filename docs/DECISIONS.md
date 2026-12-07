# Decisions log

Every architecture decision goes here: what, why, and when. Newest at the bottom of each section.
If a decision here conflicts with `MASTER_PROMPT.md`, this file wins (it records the owner's later choice).

## Decisions

| ID | Date | Decision | Why |
| --- | --- | --- | --- |
| D-001 | 2026-12-07 | **uv** manages Python 3.12, dependencies and the lock file (`uv.lock`). Commands run via `uv run`. | Owner choice. One tool, reproducible installs, no venv to activate. |
| D-002 | 2026-12-07 | Keep the **master prompt's `/app` layout** (`telegram/ agents/ contracts/ services/ core/ db/`), not a `src/` + `api/domain/infra` layout. | Owner choice. Matches the docs and skills. We keep the layering rule anyway: `core/` and `contracts/` are pure (no I/O, no clock reads, no network); only `db/` and `services/` have side effects. |
| D-003 | 2026-12-07 | **pyright (strict)** is the type checker. It replaces mypy (overrides MASTER_PROMPT §6 "mypy strict"). | Owner choice; matches the owner's global Python rules. |
| D-004 | 2026-12-07 | **structlog** for logging: key/value lines, `request_id` bound per request, JSON on Railway. | Owner choice. Makes per-request and per-user tracing and cost lookup easy. |
| D-005 | 2026-12-07 | **httpx** is a dev-only dependency. Tests call the app with `httpx.AsyncClient` + `ASGITransport`, not Starlette's `TestClient`. | Owner approved httpx. Starlette now wants `httpx2` for `TestClient`, which isn't approved; the direct httpx client is fully typed and needs nothing extra. |
| D-006 | 2026-12-07 | No module-level app object or settings global. Uvicorn uses `create_app()` with `--factory`; settings come from `get_settings()` via `Depends`. | Tests can swap settings cleanly; no hidden shared state. |
| D-007 | 2026-12-07 | Example config lives in `env.example` (not `.env.example`). All `.env*` files are git-ignored. | No file whose name looks like a secrets file is ever tracked. |
| D-008 | 2026-12-07 | CI = GitHub Actions running the same four gates as `make check` (format, lint, pyright, pytest). No secrets in CI; evals never run there. | It will run once the repo is pushed to GitHub (no remote yet). |
| D-009 | 2026-12-07 | Confirmed product defaults (below). | Confirmed by owner. |
| D-010 | 2026-12-07 | Spec features with no phase in the master prompt are **in scope** and assigned to phases (see plan): menu photo, web charts, animations, monthly and strength reports, smart scale. The phase-0 review found more spec and §8/§9 items with no phase; those were added too (D-012). | Owner: "yes all of them". |
| D-011 | 2026-12-07 | The scheduler is split in two: `app/core/scheduler.py` is pure (given the user's profile, today's logs and `now`, it decides what to send, skip or remind), and `app/services/scheduler.py` holds the APScheduler wiring. | Keeps `core/` pure (D-002) so the 7-day simulation can run with a fake clock. |
| D-012 | 2026-12-07 | Items the phase-0 review found missing from the plan are now in it, each tagged *(D-012)* below. | Every spec feature needs a home. |
| D-013 | 2026-12-07 | **asyncpg** (direct Postgres) for the repository layer; Supabase Storage through small `httpx` calls (httpx becomes a runtime dependency). | Owner choice. Real transactions, plain-SQL migrations, typed results. |
| D-014 | 2026-12-07 | Local Postgres in Docker (`docker compose`) for dev and tests; CI runs the same Postgres as a service container. Supabase is the real database. | Tests run offline and free; Phase 1 can start before the Supabase project exists. |
| D-015 | 2026-12-07 | **DB-enforced RLS.** The app connects as a limited role (`mizan_app`, no `BYPASSRLS`). Every query runs in a transaction that first sets `app.user_id`; RLS policies allow only rows where `user_id` matches it. Migrations run as the admin role. | Owner choice. Isolation holds even if a query forgets its filter; matters once friends join. |
| D-016 | 2026-12-07 | Telegram runs in **polling** mode locally (`make bot`) and **webhook** mode on Railway, chosen by `TELEGRAM_MODE`. Same handlers. | A laptop has no public HTTPS address for a webhook. |
| D-017 | 2026-12-07 | **Owner approved.** Phase 1 onboarding uses short questions with tap buttons, no LLM; onboarding by voice note moves to Phase 2, when Whisper and the Food Logger arrive. | Phase 1 then needs only the Telegram token, plus Supabase at the end. |
| D-018 | 2026-12-07 | The owner is identified by `OWNER_TELEGRAM_ID` (env). An unknown user gets a polite refusal that includes their numeric Telegram id, which is how the owner finds theirs. | Invite-only from the first message; no admin bootstrapping race. |
| D-019 | 2026-12-07 | Fixed user-facing texts (buttons, onboarding questions, refusals) live in `app/telegram/strings/en.toml` and `fa.toml`, not in Python. `mixed` uses the Persian texts. LLM prompts stay in `/prompts`. | Translations in one place; no hard-coded user text in code. |
| D-020 | 2026-12-07 | Two `source` values beyond MASTER_PROMPT §3: `telegram_button` (a tapped answer) and `system` (computed by our code, e.g. targets). Also: `profiles` gets the four check-in times (`slot_*`) and `users.pending_step` (what the bot is waiting for, so onboarding resumes after a restart). Onboarding refuses users under 18. | Needed by onboarding and /settings; under-18s shouldn't get calorie-deficit coaching. |
| D-021 | 2026-12-07 | Hardening from the Phase 1 review: (a) helper functions live in a private schema `app_private` that Supabase's REST API doesn't serve, executable only by `mizan_app`; Supabase's `anon`/`authenticated` roles are stripped of all access at the end of every migration, incl. default privileges; (b) `mizan_app` may update only `name, timezone, language, display_units, pending_step` on `users`; (c) child rows (`meal_items`, `workout_sets`) reference parent `(id, user_id)` so they can't point at another user's rows; (d) tests run on a separate Postgres server (port 54330) that imitates Supabase's default grants; (e) a bare hour is read in the question's context (bedtime "11" = 23:00); in US units a bare weight under 80 asks for a unit; (f) /settings can correct every profile answer, menus close with Done or by typing; (g) ruff's RUF001/RUF003 are off (bilingual text). | Review found an anon-key path to register as admin on Supabase (blocker), plus correctness and UX gaps. |

### D-009 confirmed defaults

| Setting | Default | Changeable |
| --- | --- | --- |
| Message slots | 08:00, 12:30, 16:30, 21:00 in the user's timezone | per user, `/settings` |
| Owner timezone | `America/Los_Angeles` | per user |
| 7-day report | Monday morning slot | n/a |
| Weekly summary + next week's targets | Sunday night slot | n/a |
| Language | `en` | per user (`en`, `fa`, `mixed`) |
| Display units | US (lb, oz, fl oz, ft/in); storage is always metric | per user |
| Daily cost alert | owner alerted in Telegram above $1/day | env `DAILY_COST_ALERT_USD` |
| Voice replies | off by default; when on, under 30 seconds | per user (`message_mode`) |

## Plan for phases 1–7

Each phase ends with: `make check` green, `qa-reviewer` review, a short report to the owner, and a **stop for approval**.
"Ask first" lists what needs the owner before that phase starts (accounts, keys, new dependencies, design choices).

### Phase 1: Echo bot + database
Detailed plan, in build order:

1. **Dependencies** (approved): `asyncpg`, `python-telegram-bot`, `tzdata`; `httpx` moves from dev to runtime (D-013). `anthropic` and `openai` are added in Phase 2, when first used.
2. **Local database** (D-014): `docker-compose.yml` with Postgres 17; `make db-up` / `make db-down`; CI gets the same Postgres as a service.
3. **Migrations:** `app/db/migrations/0001_init.sql` creates every table in MASTER_PROMPT §3, with `id`, `user_id`, `created_at`, `source`, `raw_input`, metric units, `(user_id, time)` indexes, and RLS (D-015). A small runner (`app/db/migrate.py`, `make migrate`) applies new files once, in order, and records them in a `schema_migrations` table.
4. **Repository layer:** a connection pool, then `users` and `profiles` repositories returning pydantic models. Every function takes `user_id`.
5. **Telegram** (D-016): a bot factory shared by polling (`make bot`) and webhook (`POST /telegram/webhook`, rejected unless the `X-Telegram-Bot-Api-Secret-Token` header matches); invite-only (D-018).
6. **`/start` onboarding** (D-017): about 10 short questions, buttons where possible: name; sex; birth date; height; current weight; goal weight; activity level; conditions and medications (a "doctor first" note if any); foods avoided; wake/sleep times → do-not-disturb; language; units; timezone. Typed answers like `5'7"` or `165 lb` are parsed by code and stored metric. Answers are saved as you go, so a half-finished onboarding resumes where it stopped.
7. **`/settings`:** language, units, timezone, the four message times. Each is one tap or one short answer.
8. **Fixed texts** in `en.toml` / `fa.toml` (D-019).

- **Tests:** migrations apply on an empty DB; repository round-trips; multi-user isolation (user A never reads user B); webhook secret rejected when wrong or missing; unknown user refused; onboarding flow step by step, with resume; height/weight parsing; timezone validation; settings persist; language switching en/fa/mixed *(D-012)*.
- **Ask first:** Supabase project + `DATABASE_URL` (needed only for the final check); `OWNER_TELEGRAM_ID`.
- **Done when:** the owner completes onboarding in Telegram against the Supabase database and the profile row is correct.

### Phase 2: Logging
- **Build:** onboarding by one voice note (Whisper + LLM fill the same profile fields as the Phase 1 questions; D-017); contracts (`RouteDecision`, `FoodLogDraft`, `ActivityLogDraft`) with validate → one retry → clarifying-question fallback; Router, Food Logger (text, voice, photo; vision) and Activity Logger agents plus their prompt files; `services/units.py` (any unit → metric, display in US); `services/usda.py` cross-check (`source=usda` vs `ai_estimate`); low/mid/high calorie ranges; repeat meals ("usual breakfast"); one-line confirm/correct flow; water, weight, sleep, supplements and day tags; check-ins for mood, stress, hunger and cravings *(D-012)*; waist and progress photos into `body_measures` *(D-012)*; meal and progress photos in a private Supabase bucket, read only through short-lived signed URLs *(D-012)*; prompt caching for `master.md` and module prompts *(D-012)*.
- **Tests:** contract tests, units tables, USDA fallback; golden evals from MASTER_PROMPT §8 (`make eval`).
- **Ask first:** USDA API key (free).
- **Done when:** all golden logging evals pass and a full day can be logged by voice only.

### Phase 3: Core logic (pure Python, no LLM)
- **Build:** `core/trend_weight.py` (EMA α=0.1, carry forward), `core/tdee.py` (Mifflin-St Jeor × activity; adaptive TDEE over 14–21 days, 50/50 blend), `core/targets.py` (deficit 0.5–1%/week, 25% cap, calorie floor, protein 1.8 g/kg, fiber, water, steps), consistency score (weekends separate), plateau and spike detection. Each constant is logged here with its source.
- **Tests:** hand-checked fixtures for every formula (e.g. 75 kg → ~135 g protein/day, ~35 g/meal).
- **Done when:** unit tests cover every formula.

### Phase 4: Scheduler + Coach
- **Build:** pure slot logic in `core/scheduler.py` + APScheduler wiring in `services/scheduler.py` (D-011) with per-user timezone jobs; four slots; do-not-disturb respected; skip-if-logged / confirm-only; at most one reminder per slot; `schedule_state` written on every send and skip; Coach agent (morning tip, midday nudge, afternoon, night wrap-up 40–60 words); length enforcement in code (truncate and retry); daily cost check with $1 alert. daily streaks and small wins in the wrap-up *(D-012)*; optional voice replies through OpenAI TTS, under 30 s, when `message_mode=voice` *(D-012)*. **Extra (D-010):** menu photo → best option for today's remaining targets.
- **Tests:** simulated 7-day run (fake clock) checking no repeats, length limits, DND and weekend messages.
- **Done when:** the simulated 7-day run produces correct, non-repeating messages within the length limits.

### Phase 5: Reports + charts
- **Build:** Analyst (Sonnet) and Reporter agents; pattern detection such as "slept under 6 h → ate more next day", stored in `insights` *(D-012)*; matplotlib charts (trend weight, calories/protein vs target, steps, sleep, water, strength) saved to a private Supabase bucket; Monday 7-day report; Sunday weekly summary with the target adjustment. **Extras (D-010):** monthly long-term trend (weight + waist since start); strength progress every two weeks; celebration animations (goal reached, new record, long streak) as short GIF/MP4 rendered by matplotlib.
- **Ask first:** animation format and whether it needs an extra dependency.
- **Done when:** the Monday report renders correctly on a phone.

### Phase 6: Apple Health + deploy
- **Build:** bearer-token health webhook; route uvicorn and stdlib logs through structlog so all logs are JSON on Railway; `docs/APPLE_HEALTH_SETUP.md` (iOS Shortcut or Health Auto Export); Railway deploy; monitoring; daily cost log; `/export` and `/delete_my_data` before inviting friends. **Extra (D-010):** smart scale sync through Apple Health (most smart scales write weight there), so the same webhook covers it.
- **Also (from the Phase 1 review):** register the webhook with Telegram (`setWebhook` with `secret_token` and `allowed_updates = message, callback_query`); webhook updates can arrive concurrently, so serialize updates per user (e.g. a per-user lock or a row lock on `users`) so a double send can't race on `pending_step`.
- **Ask first:** Railway account; whether Health Auto Export (paid app) or a free Shortcut is used.
- **Done when:** steps and sleep arrive automatically for 3 nights.

### Phase 7: Interactive web charts (extra, D-010)
- **Build:** a small read-only web page served by FastAPI with interactive versions of the charts, opened from a short-lived signed link sent in Telegram (no login, link expires).
- **Ask first:** charting approach (two options with tradeoffs at that point, e.g. a JS chart library from a CDN vs Python-generated HTML).
- **Done when:** the link from a report opens the owner's interactive charts on a phone and expires as designed.
