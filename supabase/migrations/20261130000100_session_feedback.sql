-- Session feedback (docs/feedback/CONTRACT.md): what the listener said or typed about a brief, a
-- session or the app itself, from the feedback button or the voice agent's session_feedback tool.
-- Read by scripts/feedback_report.py for review; the app never changes itself from it at runtime.
create table if not exists session_feedback (
  id          text primary key,
  user_id     uuid not null references profiles (user_id) on delete cascade,
  run_id      text not null default 'live',  -- as on every per-user table (eval runs stay apart)
  -- No foreign keys on brief_id / session_id: scripts/rebrief.py deletes and rebuilds a brief (and
  -- its sessions), and the feedback must keep pointing at what it was about (the trace file stays).
  brief_id    text,
  session_id  text,
  source      text not null check (source in ('button', 'voice', 'typed')),
  moment      text not null check (moment in ('anytime', 'brief_end', 'session_end', 'in_conversation')),
  text        text not null,
  topic       text,
  story_ref   text,
  status      text not null default 'new' check (status in ('new', 'reviewed')),
  created_at  timestamptz not null default now()
);
create index if not exists session_feedback_user_created_idx on session_feedback (user_id, created_at);

-- Per-user table: a user sees and writes only their own rows (same policy as ratings, 20261105000200_rls.sql).
alter table session_feedback enable row level security;
drop policy if exists user_isolation on session_feedback;
create policy user_isolation on session_feedback to app_rw
  using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
grant select, insert, update, delete on session_feedback to app_rw;

-- Supabase Data API roles get nothing (all access goes through our API).
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on session_feedback from anon';
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    execute 'revoke all on session_feedback from authenticated';
  end if;
end
$$;
