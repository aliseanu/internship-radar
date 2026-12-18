-- 0007_application_questions.sql
-- Queries from companies ("Rückfragen"): what was asked, and closing a query once it is answered
-- or turned out irrelevant.
--
-- The local model writes a one-sentence summary of the question; the mail text itself is still
-- not stored. A query is opened when an application moves to status 'rueckfrage' and remembers
-- the status before it, so closing it can go back to exactly that status.

ALTER TABLE mail_messages ADD COLUMN question_summary text
    CHECK (question_summary IS NULL OR length(question_summary) <= 200);

COMMENT ON COLUMN mail_messages.question_summary IS
    'What the company asks for, summarised by the local model; only for status rueckfrage.';

CREATE TABLE application_questions (
    id               bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id   bigint      NOT NULL REFERENCES applications (id) ON DELETE CASCADE,
    -- The mail with the query; NULL when the status was set by hand.
    gmail_id         text        REFERENCES mail_messages (gmail_id) ON DELETE SET NULL,
    previous_status  text        NOT NULL CHECK (previous_status IN (
                         'gefunden', 'beworben', 'eingangsbestaetigung', 'in_pruefung',
                         'interview_einladung', 'zusage', 'absage', 'zurueckgezogen')),
    opened_at        timestamptz NOT NULL DEFAULT now(),
    closed_at        timestamptz,
    -- beantwortet / irrelevant: closed by the user in the dashboard;
    -- ueberholt: the status moved on by itself (a later mail or a change by hand).
    closed_reason    text        CHECK (closed_reason IN ('beantwortet', 'irrelevant', 'ueberholt')),
    CHECK ((closed_at IS NULL) = (closed_reason IS NULL))
);

-- At most one open query per application.
CREATE UNIQUE INDEX application_questions_open_idx
    ON application_questions (application_id) WHERE closed_at IS NULL;
-- A mail opens a query at most once, so a closed query is never reopened by the same mail.
CREATE UNIQUE INDEX application_questions_mail_idx
    ON application_questions (gmail_id) WHERE gmail_id IS NOT NULL;

-- Applications already in status 'rueckfrage': open a query for each. The mail is the latest
-- query mail assigned to it; the previous status is the last other status in its history.
-- Their mails were classified before this migration, so they have no summary.
INSERT INTO application_questions (application_id, gmail_id, previous_status, opened_at)
SELECT a.id,
       (SELECT m.gmail_id FROM mail_messages m
        WHERE m.application_id = a.id AND m.status = 'rueckfrage'
        ORDER BY m.received_at DESC LIMIT 1),
       coalesce(
           (SELECT e.status FROM application_events e
            WHERE e.application_id = a.id AND e.status <> 'rueckfrage'
            ORDER BY e.occurred_on DESC, e.id DESC LIMIT 1),
           'beworben'),
       a.updated_at
FROM applications a
WHERE a.status = 'rueckfrage';
