---
name: add-migration
description: Write a SQL migration with RLS policy, a repository function, and a multi-user isolation test.
---

# Add a migration

1. **File:** `app/db/migrations/NNNN_<short_name>.sql`, numbered one higher than the latest. Never edit a migration that has been applied; write a new one.
2. **Columns:** `id uuid primary key default gen_random_uuid()`, `user_id` (FK to `users`, except on `users`), `created_at timestamptz not null default now()`, `source text not null` (check constraint on the allowed values), and `raw_input text` on log tables. Metric units only (`_g`, `_ml`, `_kg`, `_cm`, `kcal`).
3. **Index** `(user_id, <time column>)` for log tables.
4. **RLS:** `alter table ... enable row level security;` plus policies so a user only reaches rows where `user_id` matches them. The backend's service key bypasses RLS, so repository functions must also filter by `user_id`.
5. **Repository function** in `app/db/<table>.py`: async, takes `user_id` as the first argument, returns pydantic models (not raw dicts).
6. **Tests:** round-trip insert/read, plus isolation: create users A and B, write for A, assert B's read returns nothing.
7. Record the table change in `docs/DECISIONS.md` if it alters the data model in MASTER_PROMPT §3.
8. Run `make check`; apply with `make migrate` only after the owner approves.
