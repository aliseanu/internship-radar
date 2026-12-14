-- Application tracker: the candidate's own applications, their status history and the mails
-- that were already looked at. Private data: stays in this database, never sent to a cloud LLM.
--
-- Status flow: gefunden -> beworben -> eingangsbestaetigung -> in_pruefung / rueckfrage ->
-- interview_einladung -> zusage; absage and zurueckgezogen can end the flow at any point.
-- Values are German on purpose: they are the user's vocabulary and shown as-is in the dashboard.

CREATE TABLE applications (
    id                bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- A found posting this application belongs to (optional: many applications are made for
    -- postings the radar does not cover).
    job_id            bigint      REFERENCES jobs (id) ON DELETE SET NULL,
    company_name      text        NOT NULL CHECK (company_name <> ''),
    title             text        NOT NULL DEFAULT '',
    status            text        NOT NULL CHECK (status IN (
                          'gefunden', 'beworben', 'eingangsbestaetigung', 'in_pruefung',
                          'rueckfrage', 'interview_einladung', 'zusage', 'absage',
                          'zurueckgezogen')),
    applied_on        date,
    deadline          date,
    location          text        NOT NULL DEFAULT '',
    channel           text        NOT NULL DEFAULT '',
    -- Only the domain of the company's sender address (e.g. "pwc.com"), used to assign mails.
    -- No names or personal addresses of recruiters are stored.
    sender_domain     text        NOT NULL DEFAULT '' CHECK (sender_domain = lower(sender_domain)),
    link              text        NOT NULL DEFAULT '',
    -- Belongs to the user: automatic updates never write here.
    note              text        NOT NULL DEFAULT '',
    appointment_date  date,
    appointment_time  time,
    appointment_kind  text        NOT NULL DEFAULT '',
    -- Id from an import source (the old Claude artifact) so a second import changes nothing.
    import_ref        text        UNIQUE,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (appointment_time IS NULL OR appointment_date IS NOT NULL)
);

CREATE INDEX applications_job_idx ON applications (job_id) WHERE job_id IS NOT NULL;

-- Every mail the tracker looked at, so a run only processes new mails. Subject and the model's
-- answer are kept for the overview and for checking the classifier; the mail body is not stored.
CREATE TABLE mail_messages (
    gmail_id            text        PRIMARY KEY,
    thread_id           text        NOT NULL DEFAULT '',
    received_at         timestamptz NOT NULL,
    sender_domain       text        NOT NULL DEFAULT '',
    subject             text        NOT NULL DEFAULT '',
    -- 'skipped': removed by the rule-based pre-filter, no model call.
    outcome             text        NOT NULL CHECK (outcome IN
                            ('skipped', 'classified', 'failed')),
    skip_reason         text,
    is_application_mail boolean,
    status              text        CHECK (status IN (
                            'eingangsbestaetigung', 'interview_einladung', 'absage', 'zusage',
                            'rueckfrage', 'sonstiges')),
    company             text,
    job_title           text,
    appointment         text,
    reason              text,
    model               text,
    duration_ms         integer     CHECK (duration_ms >= 0),
    error               text,
    application_id      bigint      REFERENCES applications (id) ON DELETE SET NULL,
    processed_at        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX mail_messages_received_idx ON mail_messages (received_at DESC);

CREATE TABLE application_events (
    id              bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id  bigint      NOT NULL REFERENCES applications (id) ON DELETE CASCADE,
    occurred_on     date        NOT NULL,
    status          text        NOT NULL CHECK (status IN (
                        'gefunden', 'beworben', 'eingangsbestaetigung', 'in_pruefung',
                        'rueckfrage', 'interview_einladung', 'zusage', 'absage',
                        'zurueckgezogen')),
    note            text        NOT NULL DEFAULT '',
    source          text        NOT NULL CHECK (source IN ('mail', 'manual', 'import')),
    gmail_id        text        REFERENCES mail_messages (gmail_id) ON DELETE SET NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX application_events_app_idx ON application_events (application_id, occurred_on);

ALTER TABLE runs DROP CONSTRAINT runs_command_check;
ALTER TABLE runs ADD CONSTRAINT runs_command_check
    CHECK (command IN ('fetch', 'enrich', 'match', 'mail'));
