-- Skill gaps: required skills that are missing most often in postings that fit the wishes of a
-- profile ('demo'). Answers "what should I learn next?".
SELECT gap                          AS missing_skill,
       count(*)                     AS postings,
       round(100.0 * count(*) / nullif(
           (SELECT count(*) FROM profile_matches WHERE profile_id = 'demo' AND fits_wishes), 0
       ), 1)                        AS pct_of_fitting_postings
FROM profile_matches m
JOIN jobs j ON j.id = m.job_id AND j.closed_at IS NULL
CROSS JOIN LATERAL unnest(m.missing_must) AS gap
WHERE m.profile_id = 'demo' AND m.fits_wishes
GROUP BY gap
ORDER BY postings DESC, gap
LIMIT 15;
