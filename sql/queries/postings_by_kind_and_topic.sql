-- Open, enriched postings by kind (internship, working student, ...) and topic.
WITH latest AS (
    SELECT DISTINCT ON (e.job_id) e.job_kind, e.topic
    FROM job_enrichment e
    JOIN jobs j ON j.id = e.job_id AND e.description_hash = j.current_hash
    WHERE j.closed_at IS NULL
    ORDER BY e.job_id, e.extracted_at DESC
)
SELECT job_kind, topic, count(*) AS postings
FROM latest
GROUP BY job_kind, topic
ORDER BY job_kind, postings DESC;
