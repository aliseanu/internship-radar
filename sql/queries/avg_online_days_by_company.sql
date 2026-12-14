-- How long postings stay online, per company. Measured from the first time this system saw a
-- posting (or the source's publication date, if earlier) until it disappeared; postings that are
-- still open count up to now. Meaningful only after the pipeline has run for some weeks.
SELECT c.name AS company,
       count(*)                                                              AS postings,
       count(*) FILTER (WHERE j.closed_at IS NOT NULL)                       AS closed,
       round(avg(EXTRACT(EPOCH FROM coalesce(j.closed_at, now())
                 - LEAST(j.first_seen_at, j.posted_at::timestamptz)) / 86400)::numeric, 1)
                                                                             AS avg_days_online
FROM jobs j
JOIN companies c ON c.id = j.company_id
GROUP BY c.name
ORDER BY avg_days_online DESC NULLS LAST;
