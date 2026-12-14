-- Latest fetch outcome per company and the last time it succeeded.
SELECT DISTINCT ON (c.slug)
       c.slug,
       rs.status                                          AS last_status,
       rs.finished_at                                     AS last_attempt,
       (SELECT max(rs2.finished_at)
        FROM run_sources rs2
        WHERE rs2.company_id = c.id AND rs2.status = 'ok') AS last_success,
       rs.jobs_found, rs.jobs_new, rs.jobs_closed,
       left(rs.error, 120)                                AS error
FROM companies c
JOIN run_sources rs ON rs.company_id = c.id
ORDER BY c.slug, rs.finished_at DESC;
