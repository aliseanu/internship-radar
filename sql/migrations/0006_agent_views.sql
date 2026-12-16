-- 0006_agent_views.sql
-- Read-only access for AI agents (the MCP server). Agents see public posting data only, through
-- views in their own schema `agent`. The role `radar_agent` may read these views and nothing
-- else: no table of the `public` schema, so no applications, mails or profile matches.
--
-- The views are owned by the migrating user and read the tables with the owner's rights; the
-- agent role only needs SELECT on the views themselves.

CREATE SCHEMA agent;

CREATE VIEW agent.jobs AS
SELECT j.id                               AS job_id,
       c.name                             AS company,
       j.title,
       j.url,
       j.posted_at,
       j.first_seen_at,
       j.last_seen_at,
       j.closed_at,
       coalesce(j.deadline, e.deadline)   AS deadline,
       e.job_kind,
       e.topic,
       e.start_date,
       e.duration_months_min,
       e.duration_months_max,
       e.remote,
       e.language,
       coalesce(loc.places, '{}')         AS places,
       coalesce(loc.states, '{}')         AS states,
       coalesce(sk.must, '{}')            AS must_skills,
       coalesce(sk.nice, '{}')            AS nice_skills,
       e.id IS NOT NULL                   AS enriched
FROM jobs j
JOIN companies c ON c.id = j.company_id
LEFT JOIN LATERAL (
    SELECT x.* FROM job_enrichment x
    WHERE x.job_id = j.id
    ORDER BY x.extracted_at DESC
    LIMIT 1
) e ON true
LEFT JOIN LATERAL (
    SELECT array_agg(DISTINCT coalesce(l.city, l.raw))                     AS places,
           array_agg(DISTINCT l.state) FILTER (WHERE l.state IS NOT NULL) AS states
    FROM job_locations l
    WHERE l.job_id = j.id
) loc ON true
LEFT JOIN LATERAL (
    SELECT array_agg(s.canonical_name ORDER BY s.canonical_name)
               FILTER (WHERE js.requirement = 'must') AS must,
           array_agg(s.canonical_name ORDER BY s.canonical_name)
               FILTER (WHERE js.requirement = 'nice') AS nice
    FROM job_skills js
    JOIN skills s ON s.id = js.skill_id
    WHERE js.enrichment_id = e.id
) sk ON true;

COMMENT ON VIEW agent.jobs IS
    'One row per posting with its latest LLM enrichment; public posting data only.';

CREATE VIEW agent.job_texts AS
SELECT DISTINCT ON (v.job_id) v.job_id, v.description_raw AS description, v.fetched_at
FROM job_versions v
ORDER BY v.job_id, v.fetched_at DESC;

COMMENT ON VIEW agent.job_texts IS 'Latest description of every posting.';

-- Roles exist once per server, not per database, so create the role only if it is missing.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'radar_agent') THEN
        CREATE ROLE radar_agent NOLOGIN;
    END IF;
END
$$;

-- The MCP server connects as the normal user and switches to this role (SET ROLE).
GRANT radar_agent TO CURRENT_USER;
GRANT USAGE ON SCHEMA agent TO radar_agent;
GRANT SELECT ON agent.jobs, agent.job_texts TO radar_agent;
