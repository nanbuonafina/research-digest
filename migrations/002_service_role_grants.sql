-- =====================================================================
-- Research Digest — migration 002: explicit privileges for service_role
--
-- Newer Supabase projects no longer grant table privileges automatically to
-- the Data API roles for tables created in SQL, so the backend key
-- (secret key sb_secret_... / legacy service_role) got
-- "permission denied (42501)". This grants the backend role exactly what the
-- application needs. anon/authenticated remain without any access (RLS on,
-- no policies, privileges revoked in 001).
--
-- Apply in the Supabase SQL Editor (paste & run). Idempotent.
-- =====================================================================

begin;

grant usage on schema public to service_role;

grant select, insert, update, delete on table
    public.papers,
    public.interest_profiles,
    public.paper_feedback,
    public.digest_history,
    public.digest_papers,
    public.digest_deliveries,
    public.collection_runs
to service_role;

grant select on table public.schema_migrations, public.unsent_papers to service_role;

-- Tables added by future migrations get the same privileges automatically.
alter default privileges in schema public
    grant select, insert, update, delete on tables to service_role;

insert into public.schema_migrations (version, description)
values ('002', 'explicit service_role grants')
on conflict (version) do nothing;

commit;

-- Ask PostgREST to reload its schema cache right away.
notify pgrst, 'reload schema';
