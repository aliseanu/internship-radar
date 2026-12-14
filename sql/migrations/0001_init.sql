-- 0001_init.sql
-- Initial schema for Praktikums-Radar.
--
-- Design notes
-- * Surrogate integer keys (identity columns) everywhere; natural keys are enforced with UNIQUE.
-- * Small enumerations are text + CHECK constraints instead of PostgreSQL ENUM types: adding a
--   value later is a simple constraint swap in a new migration, and the values stay readable.
-- * All timestamps are timestamptz (stored in UTC).

-- ---------------------------------------------------------------------------------------------
-- Sources
-- ---------------------------------------------------------------------------------------------

CREATE TABLE companies (
    id             integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug           text        NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]+$'),
    name           text        NOT NULL,
    source_type    text        NOT NULL CHECK (source_type IN
                       ('workday', 'eightfold', 'greenhouse', 'lever', 'amazon', 'personio')),
    source_config  jsonb       NOT NULL DEFAULT '{}'::jsonb,
    active         boolean     NOT NULL DEFAULT true,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE companies IS 'Companies to watch; synced from config/companies.yaml.';

-- ---------------------------------------------------------------------------------------------
-- Postings and their history
-- ---------------------------------------------------------------------------------------------

CREATE TABLE jobs (
    id                   bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    company_id           integer     NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
    external_id          text        NOT NULL,
    title                text        NOT NULL,
    url                  text        NOT NULL,
    employment_type_raw  text,
    posted_at            date,
    first_seen_at        timestamptz NOT NULL DEFAULT now(),
    last_seen_at         timestamptz NOT NULL DEFAULT now(),
    closed_at            timestamptz,
    current_hash         text,
    UNIQUE (company_id, external_id),
    CHECK (last_seen_at >= first_seen_at),
    CHECK (closed_at IS NULL OR closed_at >= first_seen_at)
);

COMMENT ON COLUMN jobs.closed_at IS
    'Set when the posting was missing from a complete, successful fetch of its company. '
    'NULL means the posting is online.';
COMMENT ON COLUMN jobs.current_hash IS 'SHA-256 of the normalised description of the latest version.';

-- Most queries only look at open postings.
CREATE INDEX jobs_open_by_company_idx ON jobs (company_id) WHERE closed_at IS NULL;
CREATE INDEX jobs_first_seen_idx ON jobs (first_seen_at DESC);

CREATE TABLE job_versions (
    id                bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id            bigint      NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    fetched_at        timestamptz NOT NULL DEFAULT now(),
    description_raw   text        NOT NULL,
    description_hash  text        NOT NULL
);

COMMENT ON TABLE job_versions IS 'One row per distinct description text a posting has had.';

CREATE INDEX job_versions_job_idx ON job_versions (job_id, fetched_at DESC);

CREATE TABLE job_locations (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id   bigint NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    raw      text   NOT NULL,
    city     text,
    state    text,      -- German Bundesland, e.g. 'Nordrhein-Westfalen'
    country  text,      -- ISO 3166-1 alpha-2, e.g. 'DE'
    UNIQUE (job_id, raw)
);

CREATE INDEX job_locations_state_idx ON job_locations (country, state);

-- ---------------------------------------------------------------------------------------------
-- LLM enrichment and skills
-- ---------------------------------------------------------------------------------------------

CREATE TABLE skills (
    id              integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canonical_name  text    NOT NULL UNIQUE,
    category        text    NOT NULL
);

CREATE TABLE skill_aliases (
    alias     text    PRIMARY KEY CHECK (alias = lower(alias)),
    skill_id  integer NOT NULL REFERENCES skills (id) ON DELETE CASCADE
);

COMMENT ON TABLE skill_aliases IS 'Lower-cased spellings that map to a canonical skill.';

CREATE TABLE unmapped_skills (
    raw_name       text        PRIMARY KEY CHECK (raw_name = lower(raw_name)),
    occurrences    integer     NOT NULL DEFAULT 1 CHECK (occurrences > 0),
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE unmapped_skills IS 'Skill names extracted by the LLM without a known alias; reviewed by hand.';

CREATE TABLE job_enrichment (
    id                   bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id               bigint      NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    description_hash     text        NOT NULL,
    model                text        NOT NULL,
    prompt_version       integer     NOT NULL CHECK (prompt_version > 0),
    extracted_at         timestamptz NOT NULL DEFAULT now(),
    job_kind             text        CHECK (job_kind IN
                             ('internship', 'working_student', 'thesis', 'entry_level', 'other')),
    topic                text        CHECK (topic IN
                             ('ai', 'data', 'consulting', 'software', 'cloud', 'security',
                              'hardware', 'product', 'business', 'other')),
    start_date           date,
    duration_months_min  smallint    CHECK (duration_months_min > 0),
    duration_months_max  smallint    CHECK (duration_months_max > 0),
    deadline             date,
    language             text,       -- ISO 639-1 code of the posting language, e.g. 'de'
    remote               text        CHECK (remote IN ('onsite', 'hybrid', 'remote', 'unknown')),
    raw_json             jsonb       NOT NULL,
    -- Cache key: the same text, model and prompt never needs a second LLM call.
    UNIQUE (job_id, description_hash, model, prompt_version),
    CHECK (duration_months_max IS NULL OR duration_months_min IS NULL
           OR duration_months_max >= duration_months_min)
);

CREATE INDEX job_enrichment_latest_idx ON job_enrichment (job_id, extracted_at DESC);

CREATE TABLE job_skills (
    enrichment_id  bigint  NOT NULL REFERENCES job_enrichment (id) ON DELETE CASCADE,
    skill_id       integer NOT NULL REFERENCES skills (id) ON DELETE CASCADE,
    requirement    text    NOT NULL CHECK (requirement IN ('must', 'nice')),
    PRIMARY KEY (enrichment_id, skill_id)
);

CREATE INDEX job_skills_skill_idx ON job_skills (skill_id);

-- ---------------------------------------------------------------------------------------------
-- Profile matching
-- ---------------------------------------------------------------------------------------------

CREATE TABLE profile_matches (
    job_id           bigint      NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    profile_id       text        NOT NULL,   -- 'demo' for the public example profile
    profile_version  text        NOT NULL,   -- hash of the profile file
    enrichment_id    bigint      NOT NULL REFERENCES job_enrichment (id) ON DELETE CASCADE,
    matched_skills   text[]      NOT NULL DEFAULT '{}',
    missing_must     text[]      NOT NULL DEFAULT '{}',
    missing_nice     text[]      NOT NULL DEFAULT '{}',
    rating           text        NOT NULL CHECK (rating IN ('strong', 'partial', 'weak')),
    explanation      text        NOT NULL,
    computed_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, profile_id)
);

-- ---------------------------------------------------------------------------------------------
-- Run log
-- ---------------------------------------------------------------------------------------------

CREATE TABLE runs (
    id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    command      text        NOT NULL CHECK (command IN ('fetch', 'enrich', 'match')),
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    status       text        NOT NULL DEFAULT 'running'
                     CHECK (status IN ('running', 'ok', 'partial', 'failed'))
);

CREATE TABLE run_sources (
    run_id        bigint      NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    company_id    integer     NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    status        text        NOT NULL CHECK (status IN
                      ('ok', 'failed', 'blocked', 'skipped_robots', 'skipped_inactive')),
    jobs_found    integer     NOT NULL DEFAULT 0 CHECK (jobs_found >= 0),
    jobs_new      integer     NOT NULL DEFAULT 0 CHECK (jobs_new >= 0),
    jobs_changed  integer     NOT NULL DEFAULT 0 CHECK (jobs_changed >= 0),
    jobs_closed   integer     NOT NULL DEFAULT 0 CHECK (jobs_closed >= 0),
    error         text,
    PRIMARY KEY (run_id, company_id)
);

COMMENT ON TABLE run_sources IS 'Per-company outcome of a fetch run; feeds the source-health view.';
