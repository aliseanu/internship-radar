-- New relevant postings found by the most recent successful fetch run.
WITH last_run AS (
    SELECT started_at
    FROM runs
    WHERE command = 'fetch' AND status IN ('ok', 'partial')
    ORDER BY started_at DESC
    LIMIT 1
)
SELECT c.name AS company, j.title, j.url, j.deadline,
       string_agg(DISTINCT coalesce(l.city, l.raw), ', ') AS locations
FROM jobs j
JOIN companies c ON c.id = j.company_id
LEFT JOIN job_locations l ON l.job_id = j.id
WHERE j.first_seen_at >= (SELECT started_at FROM last_run)
GROUP BY c.name, j.id
ORDER BY c.name, j.title;
