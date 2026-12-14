-- 0002_job_deadline.sql
-- Some sources (e.g. Greenhouse `application_deadline`) state an application deadline as a
-- structured field. Store it on the job itself: it is source data, not an LLM guess. The LLM
-- extraction in job_enrichment.deadline remains for deadlines that only appear in the text.

ALTER TABLE jobs ADD COLUMN deadline date;

COMMENT ON COLUMN jobs.deadline IS 'Application deadline as provided by the source system, if any.';
