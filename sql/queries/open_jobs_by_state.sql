-- Open postings per federal state (a posting with several cities counts once per state).
SELECT coalesce(l.state, '(unknown / Germany-wide)') AS state,
       count(DISTINCT j.id)                         AS open_jobs
FROM jobs j
JOIN job_locations l ON l.job_id = j.id
WHERE j.closed_at IS NULL
  AND l.country = 'DE'
GROUP BY 1
ORDER BY open_jobs DESC;
