-- Most requested skills in open postings, required (must) and optional (nice) counted separately.
-- Uses the latest enrichment of the current text of each posting.
WITH latest AS (
    SELECT DISTINCT ON (e.job_id) e.id, e.job_id
    FROM job_enrichment e
    JOIN jobs j ON j.id = e.job_id AND e.description_hash = j.current_hash
    WHERE j.closed_at IS NULL
    ORDER BY e.job_id, e.extracted_at DESC
)
SELECT s.canonical_name                                   AS skill,
       s.category,
       count(*) FILTER (WHERE js.requirement = 'must')    AS must,
       count(*) FILTER (WHERE js.requirement = 'nice')    AS nice,
       count(*)                                           AS total,
       round(100.0 * count(*) / nullif((SELECT count(*) FROM latest), 0), 1) AS pct_of_postings
FROM latest l
JOIN job_skills js ON js.enrichment_id = l.id
JOIN skills s ON s.id = js.skill_id
GROUP BY s.canonical_name, s.category
ORDER BY total DESC, skill
LIMIT 25;
