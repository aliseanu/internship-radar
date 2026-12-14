-- Matching keeps two answers apart: "does the posting fit the wishes?" and "how well do the
-- skills fit?". Store both, plus the skills the candidate is still learning (count half).

ALTER TABLE profile_matches
    ADD COLUMN fits_wishes      boolean NOT NULL DEFAULT true,
    ADD COLUMN wish_violations  text[]  NOT NULL DEFAULT '{}',
    ADD COLUMN learning_skills  text[]  NOT NULL DEFAULT '{}',
    ADD COLUMN score            real    NOT NULL DEFAULT 0 CHECK (score >= 0 AND score <= 1);

COMMENT ON COLUMN profile_matches.score IS
    'Skill fit 0..1: 75 % required skills, 25 % optional skills; learning counts half.';

-- The usual question: best matches of one profile that fit the wishes.
CREATE INDEX profile_matches_rank_idx ON profile_matches (profile_id, fits_wishes, score DESC);
