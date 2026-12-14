-- Best open postings for one profile ('demo' = public example profile): fitting wishes first,
-- then by skill score.
SELECT m.rating,
       round(m.score::numeric * 100) AS score_pct,
       c.name                        AS company,
       j.title,
       m.missing_must,
       m.wish_violations,
       j.url
FROM profile_matches m
JOIN jobs j ON j.id = m.job_id AND j.closed_at IS NULL
JOIN companies c ON c.id = j.company_id
WHERE m.profile_id = 'demo'
ORDER BY m.fits_wishes DESC, m.score DESC, j.first_seen_at DESC
LIMIT 20;
