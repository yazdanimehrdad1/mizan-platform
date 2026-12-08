-- 0002: what Phases 2-7 need on top of 0001 (D-026).
--
--  * schedule_state remembers when a check-in was sent, which question it asked,
--    and whether its one reminder went out (so messages never pile up).
--  * targets remember the expenditure estimate they were built from, so next
--    week's adaptive estimate can be blended 50/50 with it.
--  * insights can also record milestones and personal records (celebrations).
--  * health_tokens: one secret per user for the Apple Health webhook. Only a hash
--    is stored; the token itself is shown to the user once.
--  * Two more narrow doors in app_private: the scheduler's list of users, and the
--    health webhook's token -> user lookup. Both return ids only.

alter table schedule_state
  add column sent_at     timestamptz,
  add column reminded_at timestamptz,
  add column question    text;

alter table targets
  add column tdee_kcal           integer,
  add column protein_per_meal_g  numeric(6, 1);

alter table insights drop constraint insights_kind_check;
alter table insights add constraint insights_kind_check
  check (kind in ('pattern', 'plateau', 'spike', 'consistency', 'milestone', 'record'));

create table health_tokens (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null unique references users (id) on delete cascade,
  token_hash  text not null unique,  -- sha256 hex of the token
  source      source_kind not null default 'system',
  created_at  timestamptz not null default now()
);
alter table health_tokens enable row level security;
create policy own_rows on health_tokens for all to mizan_app
  using (user_id = app_private.current_user_id())
  with check (user_id = app_private.current_user_id());
grant select, insert, update, delete on health_tokens to mizan_app;

create index schedule_state_user_date on schedule_state (user_id, date);

-- Users the scheduler should look at: active and finished with onboarding.
create function app_private.scheduled_user_ids() returns setof uuid
  language sql stable security definer
  set search_path = public, pg_temp
  as $$
    select id from public.users
    where status = 'active' and (pending_step is null or pending_step not like 'onb.%')
  $$;

-- Health webhook: token hash -> user id (or nothing).
create function app_private.find_user_by_health_token(p_token_hash text) returns uuid
  language sql stable security definer
  set search_path = public, pg_temp
  as $$ select user_id from public.health_tokens where token_hash = p_token_hash $$;

revoke all on all functions in schema app_private from public;
grant execute on function app_private.scheduled_user_ids() to mizan_app;
grant execute on function app_private.find_user_by_health_token(text) to mizan_app;

-- The migration bookkeeping table: nobody but the admin role needs it. RLS with no
-- policy means "no rows" for any other role (and quiets Supabase's security advisor).
alter table schema_migrations enable row level security;

-- Supabase API roles: same lockout as 0001 for everything created here.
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
    end if;
  end loop;
end
$$;
