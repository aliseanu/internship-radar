-- Where an application came from: entered by hand (dashboard form), imported from the old
-- artifact, or created by the daily mail run from an acknowledgement mail. The dashboard marks
-- the automatic ones so they can be checked, and only those may be deleted there.
ALTER TABLE applications ADD COLUMN created_by text NOT NULL DEFAULT 'manual'
    CHECK (created_by IN ('manual', 'import', 'mail'));

UPDATE applications SET created_by = 'import' WHERE import_ref IS NOT NULL;
