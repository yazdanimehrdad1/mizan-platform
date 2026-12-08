-- 0003: how many check-in messages a user wants per day (D-035).
--
-- Counts the morning, midday and afternoon check-ins plus follow-up reminders;
-- the night wrap-up is always sent. Default 3, changeable in /settings.
-- Meals are no longer confirmed by the user (D-036): existing unconfirmed rows
-- are marked confirmed so nothing waits for a confirmation that will never come.

alter table profiles
  add column daily_reminders smallint not null default 3
    check (daily_reminders between 1 and 6);

update meals set confirmed = true where not confirmed;
