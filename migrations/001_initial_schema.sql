-- =====================================================================
-- Research Digest — migration 001: initial schema
--
-- Apply with the Supabase SQL Editor (paste & run) or with
-- `psql "$DATABASE_URL" -f migrations/001_initial_schema.sql`.
-- The script is idempotent where PostgreSQL allows it (IF NOT EXISTS),
-- and is recorded in public.schema_migrations.
-- See docs/database.md for the ER model and design decisions.
-- =====================================================================

begin;

create extension if not exists pgcrypto;  -- gen_random_uuid()

-- ---------------------------------------------------------------------
-- Migration bookkeeping
-- ---------------------------------------------------------------------
create table if not exists public.schema_migrations (
    version     text primary key,
    description text not null,
    applied_at  timestamptz not null default now()
);

-- ---------------------------------------------------------------------
-- Shared trigger: keep updated_at_db current on every UPDATE
-- ---------------------------------------------------------------------
create or replace function public.set_updated_at_db()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.updated_at_db := now();
    return new;
end;
$$;

-- ---------------------------------------------------------------------
-- papers: one row per arXiv paper (latest known version)
-- ---------------------------------------------------------------------
create table if not exists public.papers (
    id               uuid primary key default gen_random_uuid(),
    arxiv_id         text not null,
    version          integer not null default 1,
    title            text not null,
    abstract         text not null,
    authors          jsonb not null default '[]'::jsonb,
    categories       text[] not null,
    primary_category text,
    published_at     timestamptz not null,
    updated_at       timestamptz not null,
    paper_url        text not null,
    pdf_url          text,
    doi              text,
    journal_ref      text,
    comment          text,
    collected_at     timestamptz not null default now(),
    created_at       timestamptz not null default now(),
    updated_at_db    timestamptz not null default now(),

    constraint papers_arxiv_id_key unique (arxiv_id),
    constraint papers_arxiv_id_format check (
        arxiv_id ~ '^([0-9]{4}\.[0-9]{4,5}|[a-z\-]+(\.[A-Z]{2})?/[0-9]{7})$'
    ),
    constraint papers_version_positive check (version >= 1),
    constraint papers_title_not_blank check (length(btrim(title)) > 0),
    constraint papers_abstract_not_blank check (length(btrim(abstract)) > 0),
    constraint papers_authors_is_array check (jsonb_typeof(authors) = 'array'),
    constraint papers_categories_not_empty check (cardinality(categories) >= 1),
    constraint papers_paper_url_https check (paper_url ~ '^https?://')
);

comment on table public.papers is
    'Normalized arXiv metadata. Original abstract preserved verbatim (whitespace-normalized). '
    'Updated only by legitimate arXiv updates (new versions).';
comment on column public.papers.updated_at is 'arXiv <updated> timestamp of the stored version';
comment on column public.papers.updated_at_db is 'Last time this row was written by the application';

create index if not exists papers_published_at_idx on public.papers (published_at desc);
create index if not exists papers_updated_at_idx on public.papers (updated_at desc);
create index if not exists papers_categories_gin_idx on public.papers using gin (categories);
create index if not exists papers_primary_category_idx on public.papers (primary_category);

drop trigger if exists papers_set_updated_at_db on public.papers;
create trigger papers_set_updated_at_db
    before update on public.papers
    for each row execute function public.set_updated_at_db();

-- ---------------------------------------------------------------------
-- interest_profiles: versioned copies of profiles/interest_profile.md
-- ---------------------------------------------------------------------
create table if not exists public.interest_profiles (
    id           uuid primary key default gen_random_uuid(),
    name         text not null,
    content      text not null,
    content_hash text not null,
    version      integer not null,
    is_active    boolean not null default false,
    created_at   timestamptz not null default now(),

    constraint interest_profiles_name_version_key unique (name, version),
    constraint interest_profiles_version_positive check (version >= 1),
    constraint interest_profiles_content_not_blank check (length(btrim(content)) > 0)
);

-- At most one active version per profile name.
create unique index if not exists interest_profiles_one_active_idx
    on public.interest_profiles (name) where is_active;

-- ---------------------------------------------------------------------
-- paper_feedback: manual (and, later, automated) relevance judgements
-- History is append-only: a changed opinion is a new row.
-- ---------------------------------------------------------------------
create table if not exists public.paper_feedback (
    id            uuid primary key default gen_random_uuid(),
    paper_id      uuid not null references public.papers (id) on delete restrict,
    is_relevant   boolean not null,
    reason        text,
    source        text not null default 'manual',
    source_detail text,
    import_hash   text,
    created_at    timestamptz not null default now(),

    constraint paper_feedback_source_check check (source in ('manual', 'automated')),
    constraint paper_feedback_import_hash_key unique (import_hash)
);

create index if not exists paper_feedback_paper_id_idx on public.paper_feedback (paper_id);
create index if not exists paper_feedback_source_idx on public.paper_feedback (source, created_at desc);

-- ---------------------------------------------------------------------
-- digest_history: one digest per local calendar day
-- ---------------------------------------------------------------------
create table if not exists public.digest_history (
    id                 uuid primary key default gen_random_uuid(),
    digest_date        date not null,
    total_papers       integer not null default 0,
    selected_papers    integer not null default 0,
    status             text not null default 'generated',
    selection_strategy text not null default 'baseline',
    email_recipient    text,
    sent_at            timestamptz,
    markdown_path      text,
    created_at         timestamptz not null default now(),
    updated_at_db      timestamptz not null default now(),

    constraint digest_history_digest_date_key unique (digest_date),
    constraint digest_history_status_check check (
        status in ('generated', 'sending', 'sent', 'failed', 'empty')
    ),
    constraint digest_history_counts_check check (
        total_papers >= 0 and selected_papers >= 0 and selected_papers <= total_papers
    ),
    -- A digest may only be 'sent' once the provider confirmed it.
    constraint digest_history_sent_has_timestamp check (status <> 'sent' or sent_at is not null)
);

create index if not exists digest_history_status_idx on public.digest_history (status);

drop trigger if exists digest_history_set_updated_at_db on public.digest_history;
create trigger digest_history_set_updated_at_db
    before update on public.digest_history
    for each row execute function public.set_updated_at_db();

-- ---------------------------------------------------------------------
-- digest_papers: which papers went into which digest, and in what order
-- ---------------------------------------------------------------------
create table if not exists public.digest_papers (
    id               uuid primary key default gen_random_uuid(),
    digest_id        uuid not null references public.digest_history (id) on delete cascade,
    paper_id         uuid not null references public.papers (id) on delete restrict,
    position         integer not null,
    score            double precision,
    matched_keywords text[] not null default '{}',
    created_at       timestamptz not null default now(),

    constraint digest_papers_position_positive check (position >= 1),
    constraint digest_papers_digest_paper_key unique (digest_id, paper_id),
    constraint digest_papers_digest_position_key unique (digest_id, position)
);

create index if not exists digest_papers_paper_id_idx on public.digest_papers (paper_id);

-- ---------------------------------------------------------------------
-- digest_deliveries: every e-mail delivery attempt (audit trail)
-- ---------------------------------------------------------------------
create table if not exists public.digest_deliveries (
    id                  uuid primary key default gen_random_uuid(),
    digest_id           uuid not null references public.digest_history (id) on delete cascade,
    provider            text not null,
    recipient           text not null,
    status              text not null default 'pending',
    provider_message_id text,
    error_message       text,
    attempted_at        timestamptz not null default now(),
    completed_at        timestamptz,
    created_at          timestamptz not null default now(),

    constraint digest_deliveries_status_check check (status in ('pending', 'sent', 'failed')),
    constraint digest_deliveries_sent_has_id check (status <> 'sent' or provider_message_id is not null)
);

create index if not exists digest_deliveries_digest_id_idx
    on public.digest_deliveries (digest_id, attempted_at desc);

-- ---------------------------------------------------------------------
-- collection_runs: one row per collector execution
-- ---------------------------------------------------------------------
create table if not exists public.collection_runs (
    id                  uuid primary key default gen_random_uuid(),
    run_id              text,
    started_at          timestamptz not null,
    finished_at         timestamptz,
    status              text not null default 'running',
    trigger             text not null default 'manual',
    mode                text not null default 'incremental',
    window_start        timestamptz,
    window_end          timestamptz,
    categories          text[] not null default '{}',
    keywords            text[] not null default '{}',
    papers_found        integer not null default 0,
    papers_inserted     integer not null default 0,
    papers_updated      integer not null default 0,
    papers_unchanged    integer not null default 0,
    duplicates_in_batch integer not null default 0,
    invalid_entries     integer not null default 0,
    pages_fetched       integer not null default 0,
    error_message       text,
    created_at          timestamptz not null default now(),

    constraint collection_runs_status_check check (
        status in ('running', 'success', 'partial', 'failed')
    ),
    constraint collection_runs_mode_check check (mode in ('incremental', 'historical', 'ids')),
    constraint collection_runs_finished_after_start check (
        finished_at is null or finished_at >= started_at
    ),
    constraint collection_runs_counts_check check (
        papers_found >= 0 and papers_inserted >= 0 and papers_updated >= 0
        and papers_unchanged >= 0 and duplicates_in_batch >= 0 and invalid_entries >= 0
        and pages_fetched >= 0
    )
);

create index if not exists collection_runs_started_at_idx on public.collection_runs (started_at desc);
create index if not exists collection_runs_success_idx
    on public.collection_runs (window_end desc) where status = 'success';

-- ---------------------------------------------------------------------
-- unsent_papers: papers never included in a digest that was actually sent.
-- Used by the selection engine. security_invoker => RLS of the caller applies.
-- ---------------------------------------------------------------------
create or replace view public.unsent_papers
with (security_invoker = true) as
select p.*
from public.papers p
where not exists (
    select 1
    from public.digest_papers dp
    join public.digest_history dh on dh.id = dp.digest_id
    where dp.paper_id = p.id
      and dh.status = 'sent'
);

-- ---------------------------------------------------------------------
-- Security: RLS on, no policies => anon/authenticated roles see nothing.
-- The backend uses the service_role key, which bypasses RLS, from the
-- local secure environment only. Explicit revokes are defense in depth.
-- ---------------------------------------------------------------------
alter table public.schema_migrations enable row level security;
alter table public.papers enable row level security;
alter table public.interest_profiles enable row level security;
alter table public.paper_feedback enable row level security;
alter table public.digest_history enable row level security;
alter table public.digest_papers enable row level security;
alter table public.digest_deliveries enable row level security;
alter table public.collection_runs enable row level security;

revoke all on public.schema_migrations, public.papers, public.interest_profiles,
    public.paper_feedback, public.digest_history, public.digest_papers,
    public.digest_deliveries, public.collection_runs, public.unsent_papers
    from anon, authenticated;
revoke execute on function public.set_updated_at_db() from anon, authenticated, public;

insert into public.schema_migrations (version, description)
values ('001', 'initial schema')
on conflict (version) do nothing;

commit;
