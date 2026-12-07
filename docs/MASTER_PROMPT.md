# Claude Code Master Build Prompt

Dec 7, 2026

## How to use this prompt

This whole document is the prompt. Save it as `docs/MASTER_PROMPT.md` in an empty repo, save the feature spec as `docs/FEATURE_SPEC.md`, then start Claude Code in that repo and say: *"Read docs/MASTER_PROMPT.md and docs/FEATURE_SPEC.md, then begin Phase 0."*

- Claude Code builds in phases and stops for your approval at the end of each one.
- You need: a Telegram bot token (from BotFather), a Supabase project, an Anthropic API key, an OpenAI API key (Whisper), and a Railway account.
- Expected running cost for one user: about $7–12/month (verify current prices before starting).

## 1. Mission, role and non-negotiables

**Your role:** you are the lead engineer and architect for a Telegram-based AI health and weight-loss coach. You plan, delegate to subagents, write code, test it, and report. `docs/FEATURE_SPEC.md` is the product source of truth; this file is the engineering source of truth. If they conflict, stop and ask.

**What the product does:** users send food photos, voice notes or short texts in Telegram. The AI logs food, macros, water, workouts, steps, sleep, mood and supplements into a database, messages users on a smart schedule, adapts calorie targets weekly, and sends charts. It supports multiple users, each with their own profile and plan.

**Non-negotiables:**

1. **Effortless for the user.** Every manual step that can be removed is removed. One photo, one voice note or one word must be enough to log something.
2. **Short messages.** Log confirmations are one line. Scheduler questions are one sentence. Daily wrap-ups are 40–60 words. Weekly reports are under 300 words plus a chart. Voice replies are under 30 seconds. No filler.
3. **Visual first.** Numbers and comparisons go in charts or tables, not prose.
4. **Language.** Code, docs, prompts, logs and comments are in English. User-facing messages are in each user's chosen language (Persian, English or mixed).
5. **The database is the memory.** The LLM is stateless; every call is built from database context. Nothing important lives only in a prompt or a chat history.
6. **Multi-user from day one.** Every table and query is scoped by `user_id`.
7. **Safety.** Never recommend fewer calories than a safe floor, never diagnose, and suggest a doctor when conditions or medications are involved.
8. **Cheap by design.** Default to the small model; use the larger model only where listed in section 4.

## 2. Confirmed decisions, stack and repo layout

**Confirmed decisions (do not change without asking):**

- **Users:** launch single-user (the owner), but every table, query and prompt is multi-user ready so friends can be added later by invite.
- **Language:** a per-user setting (`en`, `fa`, or `mixed`), changeable via `/settings` in Telegram. Default `en`.
- **Units — input:** the user may use ANY unit or description: grams, pounds, ounces, cups, "two spoons", "a palm-sized piece", or just a photo. Never ask the user to convert. The system interprets and estimates the amount itself.
- **Units — storage:** always canonical metric in the database (grams, ml, kg, cm, kcal). Keep the user's original wording in a `raw_input` field.
- **Units — display:** per-user setting, default US (lb, oz, fl oz, ft/in).
- **Nutrition lookup:** the AI estimates grams first, then the backend checks per-100 g values against USDA FoodData Central when a match exists; otherwise uses the AI estimate and marks it `source=ai_estimate`.
- **Apple Health:** there is no server API. Ingest steps, sleep, weight and workouts through an authenticated webhook fed by an iOS Shortcut automation or the Health Auto Export app (nightly + on demand).
- **Language of the codebase:** Python. Code must be clean, typed and commented so the owner can follow it.

**Stack (the "Telegram-Python stack"):**

| Layer | Choice |
| --- | --- |
| Interface | Telegram bot (`python-telegram-bot` v21+, webhook mode) |
| Server | Python 3.12, FastAPI, deployed on Railway |
| Scheduler | APScheduler inside the app, jobs computed per user's timezone |
| Database | Supabase (PostgreSQL) + Supabase Storage for photos and charts |
| LLM | Anthropic API: `claude-haiku-5-5` default, `claude-sonnet-5-5` for weekly analysis and reports |
| Speech-to-text | OpenAI Whisper API |
| Text-to-speech (optional voice replies) | OpenAI TTS, capped at 30 s |
| Charts | matplotlib, sent as PNG |
| Nutrition data | USDA FoodData Central API |
| Config | `pydantic-settings`, secrets only in env vars |

Verify current library versions and model names in the official docs before pinning.

**Repo layout:**

```
/app
  main.py              # FastAPI app, Telegram + health webhooks
  telegram/            # handlers, commands (/start, /settings, /today, /week)
  agents/              # runtime agents (router, food, activity, coach, reporter)
  contracts/           # pydantic models = JSON contracts between agents
  services/            # llm.py, whisper.py, usda.py, charts.py, units.py
  core/                # trend_weight.py, tdee.py, targets.py, scheduler.py
  db/                  # repository layer, migrations (SQL)
/prompts
  master.md
  modules/             # profile.md, intake.md, scheduler.md, analysis.md, reports.md
  tasks/               # food_from_photo.md, morning.md, night_wrapup.md, weekly_report.md ...
/tests                 # unit, contract, golden-message evals
/docs                  # MASTER_PROMPT.md, FEATURE_SPEC.md, DECISIONS.md
/.claude               # agents/, skills/
CLAUDE.md
```

## 3. Data model (Supabase / PostgreSQL)

Every table has `id`, `user_id` (except `users`), `created_at`, and `source` (`telegram_text`, `telegram_voice`, `telegram_photo`, `apple_health`, `scheduler`, `ai_estimate`, `usda`). Every log row keeps `raw_input` (the user's exact words or file id). Enable row-level security keyed on `user_id`. Write migrations as plain SQL files in `/app/db/migrations`.

| Table | Key columns |
| --- | --- |
| `users` | telegram_id, name, timezone, language, display_units, status (active/invited), is_admin |
| `profiles` | sex, birth_date, height_cm, goal_weight_kg, activity_level, conditions, medications, food_dislikes, repeat_meals (jsonb), training_setup, dnd_start, dnd_end, message_mode (text/voice) |
| `targets` | week_start, kcal, protein_g, fiber_g, water_ml, steps, method (formula/adaptive) |
| `meals` | eaten_at, meal_type, photo_path, confidence, kcal_total, protein_g, carbs_g, fat_g, fiber_g, sodium_mg, confirmed |
| `meal_items` | meal_id, food_name, grams, kcal, protein_g, carbs_g, fat_g, fiber_g, usda_fdc_id, estimate_low_kcal, estimate_high_kcal |
| `weights` | measured_at, weight_kg, trend_kg |
| `body_measures` | measured_at, waist_cm, body_fat_pct, photo_path |
| `water` | logged_at, ml |
| `activity_daily` | date, steps, active_minutes, vigorous_minutes |
| `workouts` | started_at, type (strength/cardio), duration_min, intensity, notes |
| `workout_sets` | workout_id, exercise, set_no, reps, load_kg |
| `sleep` | date, hours, quality_1_5 |
| `checkins` | date, mood_1_5, stress_1_5, hunger_1_5, cravings, note |
| `supplements` | taken_at, name, dose |
| `day_tags` | date, tag (high_salt, alcohol, period, travel, sick) |
| `messages` | direction (in/out), kind, text, tokens_in, tokens_out, cost_usd |
| `insights` | date, kind (pattern/plateau/spike/consistency), text, data (jsonb) |
| `schedule_state` | date, slot (morning/midday/afternoon/night), status (pending/sent/skipped/answered) |

Store estimate ranges (low / high) for AI calorie estimates so reports can show min, average and max.

## 4. Runtime agents and contracts

Runtime agents are LLM calls inside the running app, each with one job, one prompt file and one pydantic output model. Agents never talk to each other directly or touch the database: the Python orchestrator passes validated contracts between them and does all reads and writes. Every LLM output is JSON validated against its contract; on failure, retry once with the validation error appended, then fall back to a short clarifying question.

```
Telegram user  <-->  +------------------------+  -->  Router          (Haiku)
Apple Health   --->  |     Orchestrator       |  -->  Food Logger     (Haiku, vision)
Scheduler      --->  |  (FastAPI, Python)     |  -->  Activity Logger (Haiku)
                     |  - validates contracts |  -->  Coach           (Haiku)
                     |  - units, USDA, math   |  -->  Analyst         (Sonnet)
                     |  - charts and replies  |  -->  Reporter        (Haiku)
                     |  - only DB reader/writer|      (JSON contracts in and out)
                     +-----------+------------+
                                 |
                        Supabase (the memory)
```

Every input goes through the orchestrator; agents only see the context it builds and return a contract.

| Agent | Model | Input | Output contract | Job |
| --- | --- | --- | --- | --- |
| Router | Haiku | `InboundMessage` | `RouteDecision` | Classify intent: food, water, workout, weight, sleep/check-in, supplement, setting, question, confirmation |
| Food Logger | Haiku (vision) | message + photo + repeat meals | `FoodLogDraft` | Identify foods, estimate grams and calories with low/high range |
| Activity Logger | Haiku | message | `ActivityLogDraft` | Parse workouts, sets, cardio, steps, water, sleep, mood |
| Coach | Haiku | `DayContext` | `CoachMessage` | Scheduler messages, daily wrap-up, next-morning tip |
| Analyst | Sonnet | `WeekContext` | `WeeklyAnalysis` | Patterns, plateau, spikes, target adjustment rationale |
| Reporter | Haiku | `WeeklyAnalysis` + chart paths | `CoachMessage` | Weekly report text under 300 words |

**Core contracts (pydantic, JSON on the wire):**

```json
RouteDecision {
  "intent": "food|water|workout|weight|checkin|supplement|setting|question|confirm|unclear",
  "confidence": 0.0,
  "needs_photo_analysis": false
}

FoodLogDraft {
  "meal_type": "breakfast|lunch|dinner|snack",
  "items": [{
    "food_name": "kuku sabzi",
    "raw_amount": "200 g",
    "grams": 200,
    "kcal_low": 300, "kcal_high": 400, "kcal_mid": 350,
    "protein_g": 14, "carbs_g": 8, "fat_g": 28, "fiber_g": 3,
    "usda_query": "vegetable omelet"
  }],
  "assumptions": ["cooked with ~1 tbsp oil"],
  "needs_confirmation": true,
  "clarifying_question": null
}

CoachMessage {
  "language": "en|fa|mixed",
  "text": "...",
  "word_count": 0,
  "attach_chart": null,
  "voice_ok": false
}
```

The orchestrator, not the LLM, does unit conversion (`services/units.py`), the USDA cross-check, and all arithmetic on totals and targets. The LLM estimates grams and food identity; code does the math.

## 5. Prompt files and response rules

Prompts live in `/prompts` as Markdown, versioned in git, and are assembled at runtime as: `master.md` + the module file + the task file + a compact context block built from the database. Never hard-code prompt text in Python.

**`master.md` must contain:**

- Identity: a concise, supportive health coach; direct, never preachy or blaming.
- Output language = `user.language`; internal reasoning and JSON keys in English.
- The length limits below, stated as hard rules.
- "If 'OK, got it' is enough, reply only that." No preamble, no restating the user's message, no filler.
- One recommendation or one question per message, maximum.
- Personalize with the user's own targets: say "your target is 35 g protein per meal", not "protein was low".
- Safety floor: never suggest intake below the safe minimum in `core/targets.py`; suggest a doctor when conditions or medications apply.
- Always return the JSON contract requested, nothing else.

**Message limits (enforce in prompt AND in code; truncate-and-retry if exceeded):**

| Message | Limit | Shape |
| --- | --- | --- |
| Log confirmation | 1 line | "Logged breakfast: ~300 kcal (235–385), 15 g protein. Target 35 g/meal." |
| Scheduler question | 1 sentence | Answerable with one word or number |
| Morning tip / night wrap-up | 40–60 words | 3 bullets: went well, fell short, tomorrow |
| Weekly report | under 300 words | chart + small table + 3 takeaways |
| Voice reply | under 30 seconds | main point only |

**Task prompts to write (one file each):** `onboarding`, `food_from_photo`, `food_from_text`, `activity_parse`, `morning`, `midday_nudge`, `afternoon`, `night_wrapup`, `weekly_report`, `plateau_explainer`, `weight_spike_explainer`, `settings_help`. Each file starts with: purpose, inputs, output contract, length limit, two good examples, one bad example.

## 6. Build-time setup: CLAUDE.md, subagents, skills

These are for Claude Code while building, not for the running app. Create them in Phase 0.

**`CLAUDE.md` (keep under ~150 lines):** project one-liner; links to `docs/MASTER_PROMPT.md`, `docs/FEATURE_SPEC.md`, `docs/DECISIONS.md`; the non-negotiables from section 1; commands (`make dev`, `make test`, `make eval`, `make migrate`, `make deploy`); code style (ruff, mypy strict, pydantic v2, async everywhere); rule: never commit secrets; rule: every change to a contract updates its tests; rule: log every architecture decision in `docs/DECISIONS.md`.

**Subagents (`.claude/agents/<name>.md`, each with name, description, tools, model in frontmatter):**

| Subagent | Owns | Must not |
| --- | --- | --- |
| `architect` | contracts, module boundaries, DECISIONS.md | write feature code |
| `db-engineer` | SQL migrations, RLS, repository layer | change contracts alone |
| `backend-engineer` | FastAPI, Telegram handlers, services, scheduler | edit prompts |
| `prompt-engineer` | `/prompts`, golden examples, length rules | change Python logic |
| `nutrition-specialist` | portion heuristics, USDA mapping, unit conversion tables | invent nutrition numbers without a source or range |
| `qa-reviewer` | tests, evals, review of every phase; fresh eyes, read-only on code | approve its own fixes |

**Hand-off contract between subagents:** every delegation includes goal, files in scope, contract(s) touched, acceptance tests, and "done means". Every subagent returns: files changed, tests run with results, open questions, and risks. The lead (you) merges, runs the full test suite, and only then marks a task done.

**Skills (`.claude/skills/<name>/SKILL.md`):**

- `add-telegram-command` — steps and template for a new command or handler, with test.
- `add-migration` — write SQL migration, RLS policy, repository function, and test.
- `write-task-prompt` — the prompt file template from section 5 plus how to add golden evals.
- `nutrition-estimate` — portion heuristics (palm, fist, spoon, cup, slice), cooking-oil assumptions, Persian dishes list, USDA lookup flow.
- `render-chart` — matplotlib style guide (one finding per chart, title states the finding, US units by default).
- `run-evals` — how to run and read golden-message evals and cost reports.

## 7. Core logic (pure Python, fully unit-tested)

All of this lives in `/app/core`, has no LLM calls, and is deterministic. Treat the constants as configurable defaults, not medical advice; document each in `DECISIONS.md` with its source.

**Trend weight:** exponential moving average of daily morning weights, α = 0.1. Missing days carry the trend forward. Store `trend_kg` on every weight row.

**Starting expenditure:** Mifflin-St Jeor BMR × activity factor from the profile.

**Adaptive expenditure (weekly, after ≥14 days of data):**

```
TDEE = avg(kcal_in) - (Δ trend_kg × 7700) / days
```

Use a 14–21 day window, only days with a confirmed food log; blend 50/50 with the previous estimate to avoid jumps.

**Targets:**

- Calories: TDEE minus a deficit sized for 0.5–1% of body weight per week; deficit capped at 25% of TDEE; never below a safe floor (default 1,500 kcal for men, 1,200 for women, configurable).
- Protein: 1.8 g/kg (range 1.6–2.2), split across meals. Example fixture: 35 y, 5'7", 165 lb (~75 kg) → about 135 g/day, ~35 g/meal.
- Fiber: 14 g per 1,000 kcal. Water: about 35 ml/kg. Steps: start from the user's 7-day average + 1,000.

**Plateau:** trend change under 0.1% of body weight across 14 days while logging consistency ≥ 80% → Analyst explains possible causes and may suggest 1–2 weeks at maintenance.

**Weight spike explainer:** scale weight > trend + 1% → check `day_tags` (salt, alcohol, period), hard training, and late meals, then explain in one line.

**Consistency score:** share of the last 7 days with food logged at least twice and a weigh-in; weekends tracked separately. Score below 50% → Coach simplifies asks (e.g. photos only).

**Scheduler:**

1. Default slots in the user's timezone: morning 08:00, midday 12:30, afternoon 16:30, night 21:00; editable in `/settings`; never inside do-not-disturb hours.
2. Before sending, read today's logs. Skip any question already answered; if something was logged, ask for confirmation only.
3. No reply → at most one reminder per slot; never stack messages.
4. Monday morning: last 7 days report with charts. Sunday night: weekly summary and next week's targets.
5. Every send and skip is written to `schedule_state`.

## 8. Build phases, tests and evals

Work one phase at a time. At the end of each phase: run all tests, have `qa-reviewer` review, write a short phase report (what works, how to try it in Telegram, open questions, cost so far), and **stop for the owner's approval**.

1. **Phase 0 — Foundations.** Repo, CLAUDE.md, subagents, skills, DECISIONS.md, config, CI with ruff/mypy/pytest. *Done when:* `make test` passes on an empty app and the plan for phases 1–6 is written in DECISIONS.md.
2. **Phase 1 — Echo bot + database.** Telegram webhook, `/start` onboarding (profile via one voice note or a few short questions), `/settings` (language, units, timezone, message times), migrations for all tables. *Done when:* the owner completes onboarding in Telegram and the profile row is correct.
3. **Phase 2 — Logging.** Router, Food Logger (text, voice, photo), Activity Logger, units service, USDA cross-check, repeat meals, confirmation flow. *Done when:* all golden logging evals pass and a full day can be logged by voice only.
4. **Phase 3 — Core logic.** Trend weight, starting and adaptive TDEE, targets, consistency, plateau and spike detection. *Done when:* unit tests cover every formula with hand-checked fixtures.
5. **Phase 4 — Scheduler and Coach.** Four daily slots, skip-if-logged, one reminder max, night wrap-up, morning tip. *Done when:* a simulated 7-day run produces correct, non-repeating messages within length limits.
6. **Phase 5 — Reports and charts.** Weekly and 7-day reports, charts for trend weight, calories/protein vs target, steps, sleep, water, strength. *Done when:* the Monday report renders correctly on a phone.
7. **Phase 6 — Apple Health + deploy.** Authenticated health webhook, iOS Shortcut setup guide in `docs/`, Railway deploy, monitoring, daily cost log. *Done when:* steps and sleep arrive automatically for 3 nights.

**Golden evals (`/tests/evals`, run with `make eval`):** each case = input + expected contract fields + tolerance + max length. Seed cases:

| Input | Expect |
| --- | --- |
| "200 g kuku sabzi with a palm-sized piece of sangak bread" | 2 items; total ~500 kcal (range ~450–550); ~20 g protein |
| "Half a 70-calorie flatbread, 2 scrambled eggs, 2 spoons homemade mashed potato with butter" | 3 items; ~235–385 kcal, mid ~300; ~15 g protein; one-line confirmation that names the 35 g/meal target |
| "Squats 3x10 at 135 lb" | 3 sets, 10 reps, 61.2 kg each |
| "slept badly, like 2" | sleep quality 2 |
| A breakfast already logged before the midday slot | midday message asks only for confirmation |

Also test: contract validation retries, length truncation, language switching (en/fa), timezone handling, and multi-user isolation (user A can never read user B).

## 9. Guardrails and working rules

**Cost:** log tokens and USD per LLM call in `messages`. Keep prompt context compact (today + 7-day summary, not raw history). Use prompt caching for `master.md` and module prompts. Alert the owner in Telegram if daily spend exceeds $1. Sonnet only for weekly analysis.

**Privacy and security:** all secrets in env vars; verify Telegram webhook secret token and a separate bearer token on the health webhook; RLS on every table; photos in a private storage bucket with signed URLs; invite-only access (unknown Telegram users get a polite refusal); `/export` and `/delete_my_data` commands before adding friends.

**Health safety:** no diagnoses; respect the calorie floor and deficit cap; if a user mentions symptoms, an eating-disorder history, pregnancy, or medications like GLP-1s, keep advice general and suggest their doctor; never shame.

**Working rules for Claude Code:**

- Plan before coding each phase; write the plan to DECISIONS.md and show it to the owner.
- Ask before: adding a paid service, changing the stack, changing a confirmed decision, or anything irreversible (deleting data, force-pushing).
- Never invent API details: check official docs for Telegram, Anthropic, Supabase, OpenAI and USDA before using them.
- Small commits with clear messages; never commit `.env`.
- Report in short form: what was done, how to test it, what's next. Explain anything non-obvious in plain language so the owner can follow the code.