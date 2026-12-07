-- 0001_init: every table from MASTER_PROMPT §3, plus row-level security (D-015).
--
-- How isolation works (plain language):
--   * The running app logs in as the limited role `mizan_app`.
--   * At the start of every transaction it runs set_config('app.user_id', <uuid>, true).
--   * Each table's policy only lets `mizan_app` see or write rows whose user_id
--     equals that setting. Forget a WHERE clause and you still only get your own rows.
--   * Looking a user up by Telegram id (before we know their user_id) goes through
--     two small SECURITY DEFINER functions at the bottom, which run with admin rights
--     but do exactly one narrow thing. They live in the `app_private` schema, which
--     Supabase's public REST API does not expose, and only `mizan_app` may call them.
--   * Supabase's public API roles (anon, authenticated) get no access to anything
--     here; see the end of this file.

-- ---------------------------------------------------------------------------
-- Role used by the running app. NOLOGIN here; `make migrate` gives it a password
-- from APP_DATABASE_URL (so no password is ever stored in this file).
-- ---------------------------------------------------------------------------
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'mizan_app') then
    create role mizan_app nologin;
  end if;
end
$$;

grant usage on schema public to mizan_app;

-- ---------------------------------------------------------------------------
-- Shared types
-- ---------------------------------------------------------------------------
-- Where a row came from. 'system' = computed by our own code (D-020).
create domain source_kind as text check (value in (
  'telegram_text', 'telegram_voice', 'telegram_photo', 'telegram_button',
  'apple_health', 'scheduler', 'ai_estimate', 'usda', 'system'
));

-- Helper functions live here, out of reach of Supabase's REST API (which serves `public`).
create schema app_private;
revoke all on schema app_private from public;
grant usage on schema app_private to mizan_app;

-- The user id set for the current transaction, or NULL if none was set.
create function app_private.current_user_id() returns uuid
  language sql stable
  as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

-- ---------------------------------------------------------------------------
-- Users and profiles
-- ---------------------------------------------------------------------------
create table users (
  id            uuid primary key default gen_random_uuid(),
  telegram_id   bigint not null unique,
  name          text,
  timezone      text not null default 'America/Los_Angeles',
  language      text not null default 'en' check (language in ('en', 'fa', 'mixed')),
  display_units text not null default 'us' check (display_units in ('us', 'metric')),
  status        text not null default 'active' check (status in ('active', 'invited')),
  is_admin      boolean not null default false,
  -- What the bot is waiting for from this user, e.g. 'onb.height' or 'set.timezone'.
  -- NULL = nothing pending. Lets a half-finished onboarding resume after a restart.
  pending_step  text,
  source        source_kind not null default 'telegram_text',
  created_at    timestamptz not null default now()
);

create table profiles (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null unique references users (id) on delete cascade,
  sex             text check (sex in ('male', 'female')),
  birth_date      date,
  height_cm       numeric(5, 1) check (height_cm between 50 and 260),
  goal_weight_kg  numeric(5, 2) check (goal_weight_kg between 25 and 400),
  activity_level  text check (activity_level in ('sedentary', 'light', 'moderate', 'very_active')),
  conditions      text,
  medications     text,
  food_dislikes   text,
  repeat_meals    jsonb not null default '[]'::jsonb,
  training_setup  text,
  dnd_start       time,          -- usual bedtime: no messages from here...
  dnd_end         time,          -- ...until usual wake time
  slot_morning    time not null default '08:00',
  slot_midday     time not null default '12:30',
  slot_afternoon  time not null default '16:30',
  slot_night      time not null default '21:00',
  message_mode    text not null default 'text' check (message_mode in ('text', 'voice')),
  source          source_kind not null default 'telegram_text',
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table targets (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  week_start  date not null,
  kcal        integer not null check (kcal > 0),
  protein_g   numeric(6, 1) not null,
  fiber_g     numeric(6, 1) not null,
  water_ml    integer not null,
  steps       integer not null,
  method      text not null check (method in ('formula', 'adaptive')),
  source      source_kind not null default 'system',
  created_at  timestamptz not null default now(),
  unique (user_id, week_start)
);

-- ---------------------------------------------------------------------------
-- Logs (every log row keeps raw_input: the user's exact words or file id)
-- ---------------------------------------------------------------------------
create table meals (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  eaten_at    timestamptz not null,
  meal_type   text check (meal_type in ('breakfast', 'lunch', 'dinner', 'snack')),
  photo_path  text,
  confidence  numeric(3, 2) check (confidence between 0 and 1),
  kcal_total  numeric(7, 1),
  protein_g   numeric(6, 1),
  carbs_g     numeric(6, 1),
  fat_g       numeric(6, 1),
  fiber_g     numeric(6, 1),
  sodium_mg   numeric(7, 1),
  confirmed   boolean not null default false,
  raw_input   text,
  source      source_kind not null,
  created_at  timestamptz not null default now(),
  unique (id, user_id)  -- lets meal_items require the SAME user's meal (see below)
);

create table meal_items (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,
  meal_id             uuid not null,
  food_name           text not null,
  grams               numeric(7, 1),
  kcal                numeric(7, 1),
  protein_g           numeric(6, 1),
  carbs_g             numeric(6, 1),
  fat_g               numeric(6, 1),
  fiber_g             numeric(6, 1),
  usda_fdc_id         integer,
  estimate_low_kcal   numeric(7, 1),
  estimate_high_kcal  numeric(7, 1),
  raw_input           text,
  source              source_kind not null,
  created_at          timestamptz not null default now(),
  -- Foreign keys ignore RLS, so (meal_id, user_id) together stops an item from
  -- pointing at another user's meal.
  foreign key (meal_id, user_id) references meals (id, user_id) on delete cascade
);

create table weights (
  id           uuid primary key default gen_random_uuid(),
  user_id      uuid not null references users (id) on delete cascade,
  measured_at  timestamptz not null,
  weight_kg    numeric(5, 2) not null check (weight_kg between 25 and 400),
  trend_kg     numeric(5, 2),
  raw_input    text,
  source       source_kind not null,
  created_at   timestamptz not null default now()
);

create table body_measures (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  measured_at   timestamptz not null,
  waist_cm      numeric(5, 1),
  body_fat_pct  numeric(4, 1),
  photo_path    text,
  raw_input     text,
  source        source_kind not null,
  created_at    timestamptz not null default now()
);

create table water (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references users (id) on delete cascade,
  logged_at  timestamptz not null,
  ml         integer not null check (ml > 0),
  raw_input  text,
  source     source_kind not null,
  created_at timestamptz not null default now()
);

create table activity_daily (
  id                uuid primary key default gen_random_uuid(),
  user_id           uuid not null references users (id) on delete cascade,
  date              date not null,
  steps             integer check (steps >= 0),
  active_minutes    integer check (active_minutes >= 0),
  vigorous_minutes  integer check (vigorous_minutes >= 0),
  raw_input         text,
  source            source_kind not null,
  created_at        timestamptz not null default now(),
  unique (user_id, date)
);

create table workouts (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  started_at    timestamptz not null,
  type          text not null check (type in ('strength', 'cardio')),
  duration_min  numeric(5, 1),
  intensity     text,
  notes         text,
  raw_input     text,
  source        source_kind not null,
  created_at    timestamptz not null default now(),
  unique (id, user_id)
);

create table workout_sets (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  workout_id  uuid not null,
  exercise    text not null,
  set_no      smallint not null check (set_no > 0),
  reps        smallint check (reps >= 0),
  load_kg     numeric(6, 2) check (load_kg >= 0),
  raw_input   text,
  source      source_kind not null,
  created_at  timestamptz not null default now(),
  foreign key (workout_id, user_id) references workouts (id, user_id) on delete cascade
);

create table sleep (
  id           uuid primary key default gen_random_uuid(),
  user_id      uuid not null references users (id) on delete cascade,
  date         date not null,
  hours        numeric(3, 1) check (hours between 0 and 24),
  quality_1_5  smallint check (quality_1_5 between 1 and 5),
  raw_input    text,
  source       source_kind not null,
  created_at   timestamptz not null default now(),
  unique (user_id, date)
);

create table checkins (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  date        date not null,
  mood_1_5    smallint check (mood_1_5 between 1 and 5),
  stress_1_5  smallint check (stress_1_5 between 1 and 5),
  hunger_1_5  smallint check (hunger_1_5 between 1 and 5),
  cravings    text,
  note        text,
  raw_input   text,
  source      source_kind not null,
  created_at  timestamptz not null default now()
);

create table supplements (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references users (id) on delete cascade,
  taken_at   timestamptz not null,
  name       text not null,
  dose       text,
  raw_input  text,
  source     source_kind not null,
  created_at timestamptz not null default now()
);

create table day_tags (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references users (id) on delete cascade,
  date       date not null,
  tag        text not null check (tag in ('high_salt', 'alcohol', 'period', 'travel', 'sick')),
  raw_input  text,
  source     source_kind not null,
  created_at timestamptz not null default now(),
  unique (user_id, date, tag)
);

-- ---------------------------------------------------------------------------
-- Bot bookkeeping
-- ---------------------------------------------------------------------------
create table messages (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  direction   text not null check (direction in ('in', 'out')),
  kind        text not null,
  text        text,
  tokens_in   integer,
  tokens_out  integer,
  cost_usd    numeric(10, 6),
  source      source_kind not null,
  created_at  timestamptz not null default now()
);

create table insights (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  date        date not null,
  kind        text not null check (kind in ('pattern', 'plateau', 'spike', 'consistency')),
  text        text not null,
  data        jsonb not null default '{}'::jsonb,
  source      source_kind not null default 'system',
  created_at  timestamptz not null default now()
);

create table schedule_state (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  date        date not null,
  slot        text not null check (slot in ('morning', 'midday', 'afternoon', 'night')),
  status      text not null check (status in ('pending', 'sent', 'skipped', 'answered')),
  source      source_kind not null default 'scheduler',
  created_at  timestamptz not null default now(),
  unique (user_id, date, slot)
);

-- ---------------------------------------------------------------------------
-- Indexes for "this user's rows over time" queries
-- ---------------------------------------------------------------------------
create index meals_user_time          on meals (user_id, eaten_at);
create index meal_items_meal          on meal_items (meal_id);
create index weights_user_time        on weights (user_id, measured_at);
create index body_measures_user_time  on body_measures (user_id, measured_at);
create index water_user_time          on water (user_id, logged_at);
create index workouts_user_time       on workouts (user_id, started_at);
create index workout_sets_workout     on workout_sets (workout_id);
create index checkins_user_date       on checkins (user_id, date);
create index supplements_user_time    on supplements (user_id, taken_at);
create index messages_user_time       on messages (user_id, created_at);
create index insights_user_date       on insights (user_id, date);

-- ---------------------------------------------------------------------------
-- Row-level security (D-015)
-- ---------------------------------------------------------------------------
alter table users enable row level security;
create policy own_row on users
  for all to mizan_app
  using (id = app_private.current_user_id())
  with check (id = app_private.current_user_id());
-- New users are created only through app_private.register_user() below. The app may
-- change only these columns of its own row: never is_admin, status or telegram_id.
grant select, delete on users to mizan_app;
grant update (name, timezone, language, display_units, pending_step) on users to mizan_app;

do $$
declare
  table_name text;
begin
  foreach table_name in array array[
    'profiles', 'targets', 'meals', 'meal_items', 'weights', 'body_measures', 'water',
    'activity_daily', 'workouts', 'workout_sets', 'sleep', 'checkins', 'supplements',
    'day_tags', 'messages', 'insights', 'schedule_state'
  ]
  loop
    execute format('alter table %I enable row level security', table_name);
    execute format(
      'create policy own_rows on %I for all to mizan_app '
      'using (user_id = app_private.current_user_id()) '
      'with check (user_id = app_private.current_user_id())',
      table_name
    );
    execute format('grant select, insert, update, delete on %I to mizan_app', table_name);
  end loop;
end
$$;

-- ---------------------------------------------------------------------------
-- The two narrow doors that run before we know who the user is
-- ---------------------------------------------------------------------------
-- Telegram id -> user id (or NULL). Returns nothing else about the user.
create function app_private.find_user_id(p_telegram_id bigint) returns uuid
  language sql stable security definer
  set search_path = public, pg_temp
  as $$ select id from public.users where telegram_id = p_telegram_id $$;

-- Create a user (idempotent: an existing Telegram id returns its existing user id).
create function app_private.register_user(p_telegram_id bigint, p_is_admin boolean)
  returns uuid
  language sql security definer
  set search_path = public, pg_temp
  as $$
    insert into public.users (telegram_id, is_admin)
    values (p_telegram_id, p_is_admin)
    on conflict (telegram_id) do update set telegram_id = excluded.telegram_id
    returning id
  $$;

-- Functions are executable by PUBLIC by default; allow only mizan_app.
revoke all on all functions in schema app_private from public;
grant execute on function app_private.current_user_id() to mizan_app;
grant execute on function app_private.find_user_id(bigint) to mizan_app;
grant execute on function app_private.register_user(bigint, boolean) to mizan_app;

-- ---------------------------------------------------------------------------
-- Supabase: its public REST API roles get nothing. This runs LAST, so it also
-- covers everything created above; and default privileges are revoked so that
-- future migrations don't silently grant them access again. On a plain local
-- Postgres these roles don't exist and this block does nothing.
-- ---------------------------------------------------------------------------
do $$
declare
  api_role text;
begin
  foreach api_role in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = api_role) then
      execute format('revoke all on all tables in schema public from %I', api_role);
      execute format('revoke all on all sequences in schema public from %I', api_role);
      execute format('revoke all on all functions in schema public from %I', api_role);
      execute format('revoke all on all functions in schema app_private from %I', api_role);
      execute format('revoke all on schema app_private from %I', api_role);
      execute format('alter default privileges in schema public revoke all on tables from %I', api_role);
      execute format('alter default privileges in schema public revoke all on sequences from %I', api_role);
      execute format('alter default privileges in schema public revoke all on functions from %I', api_role);
    end if;
  end loop;
end
$$;
