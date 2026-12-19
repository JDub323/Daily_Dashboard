"""Ordered, idempotent migrations.

`PRAGMA user_version` is the only thing that decides what has run. Migrations
are append-only: never edit a migration that has shipped, add a new one.

This replaces `_migrate`, which was a pile of `setdefault` calls plus
`_backfill_ratings` -- unordered, and with no way to know whether it had
already run, so it re-fabricated rating history on every single load.

All tables are STRICT: SQLite's default type affinity would happily store the
string "banana" in an INTEGER column, which is precisely the class of silent
corruption this rewrite exists to remove.
"""

from __future__ import annotations

import sqlite3

# Deliberately absent: any retention/pruning DELETE. The plan calls for
# bounding the unbounded tables, but the cutoff is unspecified and `daylog`
# and `day_completion` feed streak arithmetic, so a guessed cutoff silently
# breaks a streak. Pruning lands as its own migration once a policy is set.

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        -- One append-only log for both rated tracks. There is no `rating`
        -- column anywhere in this schema; the current rating is derived.
        CREATE TABLE rating_event (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL CHECK (track IN ('math', 'chess')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed')),
            -- The two invariants that keep fabricated history honest:
            -- ratings are present or absent together, and absent exactly
            -- when the row is reconstructed.
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        CREATE INDEX rating_event_track_id ON rating_event (track, id);

        CREATE TABLE math_problem (
            id            INTEGER PRIMARY KEY,
            source        TEXT    NOT NULL UNIQUE,   -- replaces math.seen
            tier          TEXT    NOT NULL,
            anchor        INTEGER NOT NULL CHECK (anchor BETWEEN 100 AND 4000),
            statement     TEXT    NOT NULL,
            answer        TEXT    NOT NULL,
            hints         TEXT    NOT NULL,          -- JSON, exactly 3
            verified_url  TEXT,
            model         TEXT    NOT NULL,
            generated_at  TEXT    NOT NULL
        ) STRICT;

        CREATE TABLE math_attempt (
            date            TEXT    PRIMARY KEY
                                    CHECK (date IS strftime('%Y-%m-%d', date)),
            problem_id      INTEGER NOT NULL REFERENCES math_problem (id),
            hints_revealed  INTEGER NOT NULL DEFAULT 0
                                    CHECK (hints_revealed BETWEEN 0 AND 3),
            status          TEXT    NOT NULL DEFAULT 'open'
                                    CHECK (status IN ('open', 'solved', 'failed')),
            score           REAL    CHECK (score IS NULL OR score BETWEEN 0.0 AND 1.0),
            CHECK ((status = 'open') = (score IS NULL))
        ) STRICT;

        -- pgn / solution / initialPly are gone with the inline board. Only
        -- `rating` still matters, as the elo opponent.
        CREATE TABLE chess_puzzle (
            id      TEXT    PRIMARY KEY,
            rating  INTEGER NOT NULL CHECK (rating BETWEEN 100 AND 4000),
            themes  TEXT    NOT NULL DEFAULT '[]',   -- JSON
            url     TEXT    NOT NULL
        ) STRICT;

        CREATE TABLE chess_attempt (
            date       TEXT PRIMARY KEY
                            CHECK (date IS strftime('%Y-%m-%d', date)),
            puzzle_id  TEXT NOT NULL REFERENCES chess_puzzle (id),
            status     TEXT NOT NULL DEFAULT 'open'
                            CHECK (status IN ('open', 'done')),
            score      REAL CHECK (score IS NULL OR score IN (0.0, 0.4, 1.0)),
            CHECK ((status = 'open') = (score IS NULL))
        ) STRICT;

        CREATE TABLE word_of_day (
            date        TEXT PRIMARY KEY
                             CHECK (date IS strftime('%Y-%m-%d', date)),
            word        TEXT NOT NULL,
            pos         TEXT NOT NULL,
            definition  TEXT NOT NULL,
            sentences   TEXT NOT NULL DEFAULT '[]',  -- JSON
            grade       TEXT                          -- JSON, NULL until graded
        ) STRICT;

        CREATE TABLE wordle_result (
            date       TEXT    PRIMARY KEY
                               CHECK (date IS strftime('%Y-%m-%d', date)),
            puzzle_no  INTEGER,                       -- "1,861" normalised to int
            guesses    INTEGER CHECK (guesses IS NULL OR guesses BETWEEN 1 AND 6),
            won        INTEGER NOT NULL CHECK (won IN (0, 1)),
            grid       TEXT    NOT NULL DEFAULT '[]', -- JSON
            CHECK (won = 0 OR guesses IS NOT NULL)    -- a win has a guess count
        ) STRICT;

        CREATE TABLE pokedoku_result (
            date     TEXT    PRIMARY KEY
                             CHECK (date IS strftime('%Y-%m-%d', date)),
            correct  INTEGER NOT NULL CHECK (correct BETWEEN 0 AND 9),
            score    INTEGER CHECK (score IS NULL OR score >= 0),
            grid     TEXT    NOT NULL DEFAULT '[]'    -- JSON
        ) STRICT;

        CREATE TABLE theorem_card (
            id         INTEGER PRIMARY KEY,
            name       TEXT    NOT NULL,
            statement  TEXT    NOT NULL,
            topic      TEXT    NOT NULL,
            due        TEXT    NOT NULL
                               CHECK (due IS strftime('%Y-%m-%d', due)),
            interval   INTEGER NOT NULL DEFAULT 1 CHECK (interval >= 1),
            ease       REAL    NOT NULL DEFAULT 2.5
                               CHECK (ease BETWEEN 1.3 AND 3.0)
        ) STRICT;

        CREATE INDEX theorem_card_due ON theorem_card (due);

        CREATE TABLE theorem_review (
            id              INTEGER PRIMARY KEY,
            card_id         INTEGER NOT NULL REFERENCES theorem_card (id) ON DELETE CASCADE,
            date            TEXT    NOT NULL
                                    CHECK (date IS strftime('%Y-%m-%d', date)),
            quality         INTEGER NOT NULL CHECK (quality BETWEEN 1 AND 4),
            interval_after  INTEGER NOT NULL CHECK (interval_after >= 1),
            ease_after      REAL    NOT NULL CHECK (ease_after BETWEEN 1.3 AND 3.0)
        ) STRICT;

        -- current / queue / archive were three lists holding one entity.
        CREATE TABLE paper (
            id           INTEGER PRIMARY KEY,
            title        TEXT    NOT NULL,
            link         TEXT    NOT NULL,
            summary      TEXT,
            published    TEXT,
            status       TEXT    NOT NULL
                                 CHECK (status IN ('surfaced', 'queued', 'read',
                                                   'skipped', 'cleared')),
            surfaced_on  TEXT,
            added        TEXT    NOT NULL,
            queue_pos    INTEGER,
            CHECK ((status = 'queued') = (queue_pos IS NOT NULL))
        ) STRICT;

        CREATE INDEX paper_queue ON paper (status, queue_pos);

        CREATE TABLE health_entry (
            metric  TEXT NOT NULL CHECK (metric IN ('weight', 'sleep')),
            date    TEXT NOT NULL
                         CHECK (date IS strftime('%Y-%m-%d', date)),
            value   REAL NOT NULL CHECK (value > 0),
            PRIMARY KEY (metric, date)     -- find-then-mutate becomes UPSERT
        ) STRICT;

        CREATE TABLE daylog (
            date  TEXT PRIMARY KEY
                       CHECK (date IS strftime('%Y-%m-%d', date)),
            text  TEXT NOT NULL
        ) STRICT;

        -- `pct` is not stored: it is done/total, and storing it alongside
        -- them let the three disagree.
        CREATE TABLE day_completion (
            date   TEXT    PRIMARY KEY
                           CHECK (date IS strftime('%Y-%m-%d', date)),
            done   INTEGER NOT NULL CHECK (done >= 0),
            total  INTEGER NOT NULL CHECK (total > 0),
            CHECK (done <= total)
        ) STRICT;

        CREATE TABLE topic_info (
            topic     TEXT PRIMARY KEY,
            textbook  TEXT NOT NULL,   -- JSON
            theorems  TEXT NOT NULL    -- JSON
        ) STRICT;
        """,
    ),
    (
        2,
        """
        -- Adds the `lapsed` state: a problem drawn and never marked,
        -- auto-scored as a failure once the day is over.
        --
        -- Both changes are CHECK constraints, which SQLite cannot ALTER, so
        -- this is the 12-step rebuild. Neither table is referenced by a
        -- foreign key, so the drop-and-rename is safe with foreign_keys ON;
        -- the copies are `SELECT` by explicit column list rather than `*` so
        -- a future column added to one and not the other fails loudly here
        -- instead of shifting values silently.

        CREATE TABLE rating_event_v2 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL CHECK (track IN ('math', 'chess')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed')),
            -- Unchanged, and still true of a lapse: only `reconstructed`
            -- fabricated its trajectory, so only `reconstructed` stores NULL.
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v2
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v2 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);

        CREATE TABLE math_attempt_v2 (
            date            TEXT    PRIMARY KEY
                                    CHECK (date IS strftime('%Y-%m-%d', date)),
            problem_id      INTEGER NOT NULL REFERENCES math_problem (id),
            hints_revealed  INTEGER NOT NULL DEFAULT 0
                                    CHECK (hints_revealed BETWEEN 0 AND 3),
            status          TEXT    NOT NULL DEFAULT 'open'
                                    CHECK (status IN ('open', 'solved', 'failed',
                                                      'lapsed')),
            score           REAL    CHECK (score IS NULL OR score BETWEEN 0.0 AND 1.0),
            -- A lapse is closed and carries score 0.0, so "open iff unscored"
            -- survives the new state unchanged.
            CHECK ((status = 'open') = (score IS NULL))
        ) STRICT;

        INSERT INTO math_attempt_v2 (date, problem_id, hints_revealed, status, score)
        SELECT date, problem_id, hints_revealed, status, score FROM math_attempt;

        DROP TABLE math_attempt;
        ALTER TABLE math_attempt_v2 RENAME TO math_attempt;
        """,
    ),
    (
        3,
        """
        -- Theorems stop being a spaced-repetition queue and become a deck you
        -- curate by hand, drawn from once a day.
        --
        -- `due`/`interval`/`ease` go: SM-2 decided *when* a card came back,
        -- and the replacement decides *how likely* it is to, from one number
        -- (days since it last appeared) computed from the draw log. Keeping
        -- the columns would leave two schedulers in the schema and one of
        -- them a lie.
        --
        -- `added` inherits the old `due`, which for a never-reviewed card was
        -- exactly its creation date -- the only cards that exist here.

        CREATE TABLE theorem_card_v2 (
            id         INTEGER PRIMARY KEY,
            name       TEXT    NOT NULL,
            statement  TEXT    NOT NULL,
            topic      TEXT    NOT NULL,
            added      TEXT    NOT NULL
                               CHECK (added IS strftime('%Y-%m-%d', added)),
            -- Retired, not deleted: an archived card stops being drawn but
            -- keeps its history, so the deck can be pruned without lying
            -- about what you have seen.
            archived   INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))
        ) STRICT;

        INSERT INTO theorem_card_v2 (id, name, statement, topic, added)
        SELECT id, name, statement, topic, due FROM theorem_card;

        -- One draw per day, and the date is the key: that is what makes a
        -- reload idempotent. Without it every GET rerolls the day's theorem,
        -- which is both a different card each refresh and a corrupt recency
        -- history.
        CREATE TABLE theorem_draw (
            date      TEXT    PRIMARY KEY
                              CHECK (date IS strftime('%Y-%m-%d', date)),
            card_id   INTEGER NOT NULL REFERENCES theorem_card_v2 (id)
                              ON DELETE CASCADE,
            -- NULL until you say. A drawn-but-unanswered card still counts as
            -- having appeared -- you saw the name.
            recalled  INTEGER CHECK (recalled IS NULL OR recalled IN (0, 1))
        ) STRICT;

        CREATE INDEX theorem_draw_card ON theorem_draw (card_id, date);

        -- The review log folds into the draw log: a graded review was an
        -- appearance, and `good`/`easy` (3-4) was a recall. GROUP BY date
        -- keeps the one-draw-per-day key from a history that allowed several.
        INSERT INTO theorem_draw (date, card_id, recalled)
        SELECT date, card_id, quality >= 3 FROM theorem_review GROUP BY date;

        DROP TABLE theorem_review;
        DROP TABLE theorem_card;
        ALTER TABLE theorem_card_v2 RENAME TO theorem_card;
        """,
    ),
    (
        4,
        """
        -- Per-area math ratings, alongside the pooled one rather than
        -- replacing it.
        --
        -- `area` NULL means "the pooled math rating" -- every row that exists
        -- today, unchanged. That is the whole trick: `current_rating('math')`
        -- gains `AND area IS NULL` and returns exactly what it returned
        -- before, so the lineage this table exists to protect is not touched.
        -- A result now writes two rows, one pooled and one for its area, and
        -- the two ratings evolve independently.
        --
        -- ADD COLUMN rather than the 12-step rebuild: the new column is
        -- nullable with no default, so there is nothing to backfill and no
        -- CHECK to retrofit onto existing rows. rating_event is the one table
        -- in this schema that cannot be regenerated, so it gets the smallest
        -- change that works.
        ALTER TABLE rating_event ADD COLUMN area TEXT;

        CREATE INDEX rating_event_area ON rating_event (track, area, id);

        -- What the problem was generated for. Nullable, and NULL on every
        -- problem that predates this: the topic they were drawn under can be
        -- guessed from the date and the rotation, but a guess written into a
        -- column reads afterwards as a record. The rotation is config and can
        -- be edited, which is exactly what makes the guess unreliable.
        ALTER TABLE math_problem ADD COLUMN topic TEXT;

        -- The resolved bucket, frozen here rather than looked up at scoring
        -- time -- the same rule `opponent` already follows. [math.areas] is
        -- config; if a topic is later reassigned to another area, the results
        -- it has already produced must stay where they were earned.
        ALTER TABLE math_problem ADD COLUMN area TEXT;
        """,
    ),
    (
        5,
        """
        -- Stop showing the same link twice.

        -- Every news link that has been put on screen, and when. Not the
        -- headline: the same URL under a re-written title is the same story,
        -- and the title is what changes when a desk updates a piece.
        CREATE TABLE seen_link (
            link        TEXT PRIMARY KEY,
            first_seen  TEXT NOT NULL
                             CHECK (first_seen IS strftime('%Y-%m-%d', first_seen)),
            last_seen   TEXT NOT NULL
                             CHECK (last_seen IS strftime('%Y-%m-%d', last_seen))
        ) STRICT;

        -- The window query is `last_seen >= ?`, and pruning is the same
        -- predicate reversed.
        CREATE INDEX seen_link_last ON seen_link (last_seen);

        -- Collapse papers already duplicated before the constraint existed.
        -- Two ways in: arXiv served the same top entry on two days (one row
        -- each), and `papers_today` raced itself -- check-then-insert with no
        -- constraint, so two tabs both saw "nothing surfaced today" and both
        -- inserted.
        --
        -- Keep the most advanced status per link, because that is the row
        -- carrying a decision: `read` beats `cleared` beats `queued` beats
        -- `skipped` beats an untouched `surfaced`. Ties go to the earliest
        -- sighting, so `surfaced_on` records when it first came up.
        DELETE FROM paper WHERE id NOT IN (
            SELECT id FROM (
                SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY link
                    ORDER BY CASE status
                                 WHEN 'read'    THEN 0
                                 WHEN 'cleared' THEN 1
                                 WHEN 'queued'  THEN 2
                                 WHEN 'skipped' THEN 3
                                 ELSE 4
                             END,
                             surfaced_on IS NULL, surfaced_on, id
                ) AS rn
                FROM paper
            ) WHERE rn = 1
        );

        CREATE UNIQUE INDEX paper_link ON paper (link);

        -- One surfaced candidate per day, enforced rather than assumed. This
        -- is what actually closes the race: the loser of two concurrent
        -- inserts now fails instead of adding a second row for the day.
        -- Partial, because a pasted queue entry has no surfaced_on and any
        -- number of those may share the NULL.
        CREATE UNIQUE INDEX paper_surfaced_day ON paper (surfaced_on)
            WHERE surfaced_on IS NOT NULL;
        """,
    ),
    (
        6,
        """
        -- Late submission: a lapsed day you actually went back and did.
        --
        -- Two new provenances, so another CHECK rebuild of rating_event --
        -- the same 12-step dance migration 2 did to add 'lapsed', and for the
        -- same reason. Migration 4 avoided a rebuild here on the grounds that
        -- this is the one table that cannot be regenerated; that argument is
        -- about *recomputing* the rows, and this copies them verbatim by
        -- explicit column list, `area` included. Both indexes come back.
        --
        --   'late'      the result itself, scored by `late_math_score`
        --   'unlapsed'  hands back exactly what the lapse took, so the late
        --               result replaces it instead of stacking on top
        --
        -- Replacing rather than stacking is what makes the stated rule true:
        -- being late costs what two hints cost. Stacking would have charged
        -- the full lapse *and* the deflated score, which is a much steeper
        -- penalty than the one advertised.

        CREATE TABLE rating_event_v3 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL CHECK (track IN ('math', 'chess')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed', 'late', 'unlapsed')),
            area           TEXT,
            -- Unchanged, and still true of both new rows: only
            -- `reconstructed` fabricated its trajectory, so only
            -- `reconstructed` stores NULL ratings.
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v3
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance, area)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance, area
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v3 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);
        CREATE INDEX rating_event_area ON rating_event (track, area, id);

        -- Finding the lapse to cancel is a per-day lookup, and the archive
        -- reads the whole span at once.
        CREATE INDEX rating_event_date ON rating_event (track, date);
        """,
    ),
    (
        7,
        """
        -- How long the problem took, self-reported in whole minutes.
        --
        -- ADD COLUMN rather than the 12-step rebuild, on migration 4's
        -- reasoning: nullable, no default, nothing to backfill. NULL is not
        -- "zero minutes" but "no time was given", which is every attempt made
        -- before today and every one made without a timer since -- and
        -- `time_multiplier` returns 1.0 for it, so an untimed solve scores
        -- exactly what it scored before this column existed.
        --
        -- SQLite accepts a CHECK on an added column (verified, not assumed).
        -- The upper bound is a day: this is a number typed into a box, and
        -- the failure mode worth catching is a stray digit turning a 30 into
        -- a 300 and quietly floor-ing a solve that deserved a bonus.
        ALTER TABLE math_attempt ADD COLUMN minutes INTEGER
            CHECK (minutes IS NULL OR minutes BETWEEN 1 AND 1440);
        """,
    ),
    (
        8,
        """
        -- How to say the word of the day.
        --
        -- Two columns rather than one: `pronunciation` is IPA, which is exact
        -- and unreadable without training, and `respelling` is the same sound
        -- written for someone who does not read IPA. Dictionaries print both,
        -- and the pair costs nothing -- it is two more fields on a generation
        -- that was already being paid for.
        --
        -- Both nullable and both NULL on every existing row. A word already
        -- generated is not regenerated to fill them in: the row is what was
        -- served that day, and paying for a second call to backfill a field
        -- onto a word from last week would be spending real money to change
        -- the historical record.
        ALTER TABLE word_of_day ADD COLUMN pronunciation TEXT;
        ALTER TABLE word_of_day ADD COLUMN respelling TEXT;
        """,
    ),
    (
        9,
        """
        -- Theorem recall becomes something you write, and something it costs
        -- you to get wrong.
        --
        -- The old answer was one bit you awarded yourself after pressing
        -- reveal, which is not recall -- the statement was on screen before
        -- the judgement was made. Now you write two things before anything is
        -- revealed: the theorem in your own words, and a problem you needed it
        -- for. An LLM grades each, and the pair moves the rating.
        --
        -- ADD COLUMN rather than a rebuild, as migration 7 did: every column
        -- here is new and nullable, and SQLite allows a CHECK on an added
        -- column. `recalled` stays and keeps its meaning -- did you know the
        -- theorem -- so the archive's "recalled 3x" counts the same thing it
        -- always did. It is now set from `explained` instead of by hand.

        ALTER TABLE theorem_draw ADD COLUMN explanation TEXT;
        ALTER TABLE theorem_draw ADD COLUMN application TEXT;
        ALTER TABLE theorem_draw ADD COLUMN explained INTEGER
            CHECK (explained IS NULL OR explained IN (0, 1));
        ALTER TABLE theorem_draw ADD COLUMN applied INTEGER
            CHECK (applied IS NULL OR applied IN (0, 1));
        ALTER TABLE theorem_draw ADD COLUMN note TEXT;

        -- A sixth provenance, so another CHECK rebuild of rating_event -- the
        -- same dance migrations 2 and 6 did, copying every column verbatim by
        -- explicit list. All three indexes come back.
        --
        --   'theorem'  a recall result, scored (explained + applied) / 2
        --
        -- It is in NOT_ATTEMPTS on the Python side, and that is the whole
        -- reason it needs its own name rather than riding in as 'measured'.
        -- The rating change is real, so unlike 'reconstructed' these rows
        -- carry ratings. What they are not is evidence about *problem
        -- solving*: remembering what Cauchy-Schwarz says is a different skill
        -- from using it under time pressure, and letting a daily recall count
        -- toward `n` would collapse K -- 96/(1 + n/8) reaches its floor in
        -- about two months at one row a day -- so a year of theorem cards
        -- would quietly stop math results from moving the rating at all.
        -- Confidence in a problem-solving rating has to be bought with
        -- problems.

        CREATE TABLE rating_event_v4 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL CHECK (track IN ('math', 'chess')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed', 'late', 'unlapsed',
                                                         'theorem')),
            area           TEXT,
            -- Unchanged, and still true of a theorem row: only
            -- `reconstructed` fabricated its trajectory, so only
            -- `reconstructed` stores NULL ratings.
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v4
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance, area)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance, area
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v4 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);
        CREATE INDEX rating_event_area ON rating_event (track, area, id);
        CREATE INDEX rating_event_date ON rating_event (track, date);
        """,
    ),
    (
        10,
        """
        -- The daily debate: a third rated track, and the two tables behind it.
        --
        -- A fifth CHECK rebuild of rating_event, for the same reason as
        -- migrations 2, 6 and 9 and by the same 12-step dance: `track` gains
        -- 'debate'. Every column is copied verbatim by explicit list -- this
        -- is still the one table in the schema that cannot be regenerated, so
        -- it is copied, never recomputed. All three indexes come back.
        --
        -- `area` carries the issue slug, exactly as it carries the
        -- mathematical area for a math row, so per-issue debate ratings need
        -- no new column and no new query: `current_rating('debate', slug)`
        -- already works. A scored debate writes two rows, pooled and issue,
        -- which is the shape `_close_math` established.

        CREATE TABLE rating_event_v5 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL CHECK (track IN ('math', 'chess', 'debate')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed', 'late', 'unlapsed',
                                                         'theorem')),
            area           TEXT,
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v5
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance, area)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance, area
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v5 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);
        CREATE INDEX rating_event_area ON rating_event (track, area, id);
        CREATE INDEX rating_event_date ON rating_event (track, date);

        -- One session a day, date-keyed -- the rule every daily table here
        -- follows, and the thing that makes a reload idempotent.
        --
        -- `issue`, `subarea`, `angle`, `format` and `anchor` are all frozen
        -- here at open time rather than recomputed from config at read time.
        -- That is the same decision `math_problem.area` and
        -- `rating_event.opponent` record: the rotation is editable, and a
        -- session must go on meaning what it meant when it was argued.
        CREATE TABLE debate_session (
            date        TEXT    PRIMARY KEY
                                CHECK (date IS strftime('%Y-%m-%d', date)),
            issue       TEXT    NOT NULL,
            subarea     TEXT    NOT NULL,
            angle       TEXT    NOT NULL,
            motion      TEXT    NOT NULL,
            format      TEXT    NOT NULL,
            side        TEXT    NOT NULL CHECK (side IN ('pro', 'con')),
            anchor      INTEGER NOT NULL CHECK (anchor BETWEEN 100 AND 4000),

            -- Was the side assigned against the stated position. Stored rather
            -- than re-derived from the weekday, because `contra_days` is
            -- config and the bonus is already baked into `anchor`.
            contra      INTEGER NOT NULL DEFAULT 0 CHECK (contra IN (0, 1)),

            -- What you thought before, and after. The pair is the only
            -- instrument here that measures being *right* rather than being
            -- persuasive, which is why it is worth two columns and a
            -- confidence each.
            position    TEXT,
            confidence  INTEGER CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 100),
            position_after   TEXT,
            confidence_after INTEGER
                        CHECK (confidence_after IS NULL OR confidence_after BETWEEN 0 AND 100),

            readings    TEXT    NOT NULL DEFAULT '[]',  -- JSON, frozen at open
            status      TEXT    NOT NULL DEFAULT 'prep'
                                CHECK (status IN ('prep', 'briefed', 'scored', 'lapsed')),
            briefed_on  TEXT    CHECK (briefed_on IS NULL
                                       OR briefed_on IS strftime('%Y-%m-%d', briefed_on)),
            scorecard   TEXT,                           -- JSON, NULL until scored
            score       REAL    CHECK (score IS NULL OR score BETWEEN 0.0 AND 1.0),

            -- Open iff unscored, the same invariant math_attempt carries. A
            -- lapse is closed and carries 0.0, so it satisfies this too.
            CHECK ((score IS NULL) = (status IN ('prep', 'briefed'))),
            -- A session cannot have been briefed without a date to count the
            -- grace period from.
            CHECK ((briefed_on IS NULL) = (status = 'prep'))
        ) STRICT;

        -- The dossier, as rows. `dossiers/<issue>.md` is rendered from this
        -- and is never read back: the database is the record, the markdown is
        -- there to be grepped.
        CREATE TABLE debate_fact (
            id      INTEGER PRIMARY KEY,
            issue   TEXT    NOT NULL,
            date    TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            claim   TEXT    NOT NULL CHECK (length(claim) >= 3),

            -- Free text, not a URL column. Usually one -- the panel offers the
            -- day's readings as one click -- but a fact can come from a book,
            -- and a schema that could not hold "Borjas, Immigration Economics,
            -- ch. 4" would be one you route around by pasting a search link.
            source  TEXT    NOT NULL CHECK (length(source) >= 4),
            stance  TEXT    NOT NULL CHECK (stance IN ('for', 'against', 'context'))
        ) STRICT;

        CREATE INDEX debate_fact_issue ON debate_fact (issue, id);
        CREATE INDEX debate_fact_date ON debate_fact (date);
        """,
    ),
    (
        11,
        """
        -- Phase 2: the overnight batch, and the week's reading.
        --
        -- No CHECK rebuild this time. Every column here is new and nullable or
        -- defaulted, and SQLite accepts a CHECK on an added column -- so this
        -- is migration 7's shape rather than migration 10's, and rating_event
        -- is not touched at all.

        -- Where today's motion came from. NULL on every session opened before
        -- this, which is honest: those were opened from the template frame,
        -- but recording that retroactively would be writing a fact from an
        -- inference. NULL reads as "before this was tracked".
        ALTER TABLE debate_session ADD COLUMN motion_source TEXT
            CHECK (motion_source IS NULL OR motion_source IN ('template', 'batch'));

        -- What makes the motion live right now: the bill number, the ruling,
        -- the date. Only the batch produces one.
        ALTER TABLE debate_session ADD COLUMN motion_note TEXT;
        ALTER TABLE debate_session ADD COLUMN motion_url TEXT;

        -- The week's reading, one row per item.
        --
        -- Rows rather than a JSON blob on the session, because two of the
        -- three things wanted from them are per-item and stateful: whether an
        -- article has been read, and which of them the day is still waiting
        -- on. A blob would mean rewriting the whole list to tick one box.
        --
        -- Keyed by the Sunday the week opens on, not by the day it is read.
        -- The list is a property of the week -- that is what makes
        -- regenerating it idempotent, and what lets Wednesday still see what
        -- Sunday was given.
        CREATE TABLE debate_reading (
            id          INTEGER PRIMARY KEY,
            week_start  TEXT    NOT NULL
                                CHECK (week_start IS strftime('%Y-%m-%d', week_start)),
            issue       TEXT    NOT NULL,
            subarea     TEXT    NOT NULL,

            kind        TEXT    NOT NULL CHECK (kind IN ('article', 'book')),
            title       TEXT    NOT NULL CHECK (length(title) >= 2),
            url         TEXT,
            author      TEXT,
            publisher   TEXT,
            published   TEXT    CHECK (published IS NULL
                                       OR published IS strftime('%Y-%m-%d', published)),
            summary     TEXT,

            -- 'left' / 'right' / 'neither' for a book; NULL for an article.
            -- A book is on a side of the argument, not of tonight's motion.
            lean        TEXT    CHECK (lean IS NULL OR lean IN ('left', 'right', 'neither')),

            -- Books are always optional; articles are required unless the
            -- generator says otherwise. A table CHECK below ties the two
            -- together so a required book cannot be written at all -- 100+
            -- book recommendations over a cycle is already the part most
            -- likely to go unread, and one that could block a day is worse.
            required    INTEGER NOT NULL DEFAULT 1 CHECK (required IN (0, 1)),

            -- NULL until ticked. A date rather than a flag: "when did I read
            -- this" is the question the dossier will want later, and a
            -- boolean cannot answer it.
            read_on     TEXT    CHECK (read_on IS NULL
                                       OR read_on IS strftime('%Y-%m-%d', read_on)),

            -- Table constraints, and they come last because SQLite says so:
            -- once a table constraint appears, no further column definition
            -- may follow it. (Putting the `required` CHECK beside the column
            -- it talks about failed here with a syntax error on the next
            -- column, which is not what the message says it is.)
            CHECK (kind = 'article' OR required = 0),

            -- One row per item per week. Regenerating a list therefore
            -- upserts rather than duplicating, and a re-run of the 3am task
            -- cannot double the week's required reading.
            UNIQUE (week_start, kind, title)
        ) STRICT;

        CREATE INDEX debate_reading_week ON debate_reading (week_start, kind, id);
        """,
    ),
    (
        12,
        """
        -- Phase 3: the theorem deck becomes two decks.
        --
        -- Argument patterns -- principal-agent, tragedy of the commons,
        -- base-rate neglect -- want exactly the machinery the theorem deck
        -- already has: curate a card when you meet one, draw one a day
        -- weighted by how long since it last appeared, answer two boxes before
        -- anything is revealed, get graded, move +/-3. Building a parallel set
        -- of tables for that would be copying a scheduler, a draw log and a
        -- grader to change which rating track the answer lands on.
        --
        -- So: a `deck` column on both tables, defaulting to 'math', which is
        -- what every existing row is.

        ALTER TABLE theorem_card ADD COLUMN deck TEXT NOT NULL DEFAULT 'math'
            CHECK (deck IN ('math', 'argument'));

        -- `theorem_draw` needs its PRIMARY KEY widened from (date) to
        -- (date, deck), so this one is the 12-step rebuild. One draw per deck
        -- per day: both decks must be able to come up on the same morning, and
        -- with the old key the second would silently lose to the first --
        -- `record_draw` inserts ON CONFLICT DO NOTHING and re-reads, so the
        -- symptom would have been the argument card quietly never appearing.
        CREATE TABLE theorem_draw_v2 (
            date         TEXT    NOT NULL
                                 CHECK (date IS strftime('%Y-%m-%d', date)),
            deck         TEXT    NOT NULL DEFAULT 'math'
                                 CHECK (deck IN ('math', 'argument')),
            card_id      INTEGER NOT NULL REFERENCES theorem_card (id)
                                 ON DELETE CASCADE,
            recalled     INTEGER CHECK (recalled IS NULL OR recalled IN (0, 1)),
            explanation  TEXT,
            application  TEXT,
            explained    INTEGER CHECK (explained IS NULL OR explained IN (0, 1)),
            applied      INTEGER CHECK (applied IS NULL OR applied IN (0, 1)),
            note         TEXT,
            PRIMARY KEY (date, deck)
        ) STRICT;

        INSERT INTO theorem_draw_v2
            (date, deck, card_id, recalled, explanation, application,
             explained, applied, note)
        SELECT date, 'math', card_id, recalled, explanation, application,
               explained, applied, note
        FROM theorem_draw;

        DROP TABLE theorem_draw;
        ALTER TABLE theorem_draw_v2 RENAME TO theorem_draw;

        -- The recency query is per deck now, so the index leads with it.
        CREATE INDEX theorem_draw_card ON theorem_draw (deck, card_id, date);
        """,
    ),
    (
        13,
        """
        -- The spelling bee: five words a day, spoken, on their own elo track.
        --
        -- The sixth CHECK rebuild of rating_event, by the same 12-step dance
        -- as migrations 2, 6, 9, 10 and 12, copying every column verbatim by
        -- explicit list. `track` gains 'spelling'. All three indexes come back.

        CREATE TABLE rating_event_v6 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL
                                   CHECK (track IN ('math', 'chess', 'debate', 'spelling')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed', 'late', 'unlapsed',
                                                         'theorem')),
            area           TEXT,
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v6
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance, area)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance, area
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v6 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);
        CREATE INDEX rating_event_area ON rating_event (track, area, id);
        CREATE INDEX rating_event_date ON rating_event (track, date);

        -- One round a day, date-keyed, like every other daily table here --
        -- which is what makes a reload idempotent rather than a reroll.
        --
        -- `words` is the drawn list frozen at open time: word, tier and
        -- anchor, exactly as `math_problem` freezes its anchor. The pool and
        -- the tier table are both editable, and a round has to go on being
        -- scored against what it was drawn as.
        CREATE TABLE spelling_round (
            date     TEXT    PRIMARY KEY
                             CHECK (date IS strftime('%Y-%m-%d', date)),
            words    TEXT    NOT NULL,           -- JSON, frozen at draw time
            answers  TEXT    NOT NULL DEFAULT '[]',  -- JSON, what you typed
            correct  INTEGER CHECK (correct IS NULL OR correct >= 0),
            status   TEXT    NOT NULL DEFAULT 'open'
                             CHECK (status IN ('open', 'done')),
            -- Open iff unscored, the invariant every attempt table here has.
            CHECK ((status = 'open') = (correct IS NULL))
        ) STRICT;

        -- Every word ever served, and how it went. This is the draw's memory:
        -- never-seen words go first, then ones you have missed and are due
        -- again, then whatever is least recent. Keyed by the word itself, so
        -- editing spelling.json cannot orphan a history.
        CREATE TABLE spelling_seen (
            word        TEXT    PRIMARY KEY,
            tier        TEXT    NOT NULL,
            first_seen  TEXT    NOT NULL
                                CHECK (first_seen IS strftime('%Y-%m-%d', first_seen)),
            last_seen   TEXT    NOT NULL
                                CHECK (last_seen IS strftime('%Y-%m-%d', last_seen)),
            asked       INTEGER NOT NULL DEFAULT 0 CHECK (asked >= 0),
            missed      INTEGER NOT NULL DEFAULT 0 CHECK (missed >= 0),
            CHECK (missed <= asked)
        ) STRICT;

        CREATE INDEX spelling_seen_tier ON spelling_seen (tier, last_seen);
        """,
    ),
    (
        14,
        """
        -- The portfolio lock: Windows Hello credentials, public halves only.
        --
        -- No rebuild and nothing else touched -- this is a new table on its
        -- own, and rating_event is not involved.
        --
        -- Storing this in `dashboard.db` rather than a file beside it is on
        -- purpose. There is no secret in the row: WebAuthn's private key never
        -- leaves the TPM, and everything here is what the browser would hand
        -- to any site that asked. What the database gives it is the gitignore
        -- entry that already exists and the backup story the rest of the
        -- personal data already has -- a credential in an untracked JSON file
        -- beside it would be one more thing to remember.
        --
        -- Several rows are allowed. One laptop needs one, but "enrol the
        -- desktop as well" should not mean deleting the credential that
        -- currently works and hoping the new one takes.
        CREATE TABLE webauthn_credential (
            -- base64url, as the browser reports it. TEXT rather than BLOB so
            -- the allowCredentials list is a straight SELECT with no encoding
            -- step between the database and the page.
            id          TEXT    PRIMARY KEY,
            public_key  BLOB    NOT NULL,   -- SPKI DER, from getPublicKey()
            alg         INTEGER NOT NULL,   -- COSE identifier: -7, -8 or -257

            -- The authenticator's own counter, for detecting a cloned
            -- credential. Windows Hello reports a constant 0 and the spec
            -- allows that, so this is frequently never anything else -- see
            -- webauthn.verify_assertion, which only treats a *regression* as
            -- evidence.
            sign_count  INTEGER NOT NULL DEFAULT 0 CHECK (sign_count >= 0),

            label       TEXT    NOT NULL DEFAULT '',
            created     TEXT    NOT NULL
                                CHECK (created IS strftime('%Y-%m-%d', created)),
            last_used   TEXT    CHECK (last_used IS NULL
                                       OR last_used IS strftime('%Y-%m-%d', last_used))
        ) STRICT;
        """,
    ),
    (
        15,
        """
        -- The trick of the day: one identity or technique from the week's
        -- topic, taught by a set of problems.
        --
        -- No rebuild of rating_event, and that is the design rather than an
        -- economy. A trick result rates on the *math* track in the `tricks`
        -- area, which is deliberately not one of the [math.areas] buckets --
        -- the same move `ARGUMENT_AREA` makes on the debate track, for the same
        -- two reasons. It keeps the result out of the per-area strip and the
        -- retrospective chart, both of which iterate the configured areas; and
        -- because `area IS NULL` is the pooled rating, writing only an area row
        -- leaves the headline math rating untouched. Applying eight problems a
        -- day to the number that means "how well do you solve competition
        -- problems" would drive its K to the floor inside a fortnight and stop
        -- the problems themselves from moving it, which is exactly the argument
        -- migration 9 made about theorem recalls.

        CREATE TABLE trick (
            id         INTEGER PRIMARY KEY,
            name       TEXT    NOT NULL,
            statement  TEXT    NOT NULL,
            idea       TEXT    NOT NULL DEFAULT '',
            topic      TEXT    NOT NULL,

            -- 'technique' is the fallback for a week whose topic has no
            -- computational shortcut in it. Recorded rather than smoothed over,
            -- so it is visible how often the coupling to the rotation is
            -- costing the day its trick.
            kind       TEXT    NOT NULL DEFAULT 'trick'
                               CHECK (kind IN ('trick', 'technique')),
            added      TEXT    NOT NULL
                               CHECK (added IS strftime('%Y-%m-%d', added))
        ) STRICT;

        -- No repeats, ever. Case-insensitive because the do-not-repeat list is
        -- a prompt payload and a model that has been told about "Vieta's
        -- formulas" will happily offer "Vieta's Formulas" back.
        CREATE UNIQUE INDEX trick_name ON trick (name COLLATE NOCASE);

        -- One round a day, date-keyed like every other daily table here. That
        -- matters more than usual: rerolling this one costs a generation, not
        -- just a different puzzle.
        --
        -- `problems` is the whole set frozen at draw time -- prompts, answers,
        -- accepted alternatives and worked lines -- for the reason
        -- `spelling_round.words` is frozen: the round has to go on being marked
        -- against what it was actually asked as.
        CREATE TABLE trick_round (
            date         TEXT    PRIMARY KEY
                                 CHECK (date IS strftime('%Y-%m-%d', date)),
            trick_id     INTEGER NOT NULL REFERENCES trick (id),

            -- The older trick that one problem in the set reaches back to.
            -- NULL on the first day and whenever the draw found nothing off
            -- cooldown -- the set is then simply one problem shorter on the
            -- new trick's own account.
            callback_id  INTEGER REFERENCES trick (id),

            problems     TEXT    NOT NULL,              -- JSON, frozen at draw
            answers      TEXT    NOT NULL DEFAULT '[]', -- JSON, what you typed
            correct      INTEGER CHECK (correct IS NULL OR correct >= 0),
            status       TEXT    NOT NULL DEFAULT 'open'
                                 CHECK (status IN ('open', 'done')),

            -- The optional problem, kept apart from the marked set. It is
            -- free text graded by a model rather than a string compare, and it
            -- can be answered after the rest of the set is closed -- so it
            -- cannot ride in `answers` without making "the round is done" mean
            -- two different things.
            challenge        TEXT,
            challenge_ok     INTEGER CHECK (challenge_ok IS NULL
                                            OR challenge_ok IN (0, 1)),
            challenge_note   TEXT,

            -- Open iff unscored, the invariant every attempt table here has.
            CHECK ((status = 'open') = (correct IS NULL)),
            -- A graded challenge has an answer behind it.
            CHECK (challenge_ok IS NULL OR challenge IS NOT NULL)
        ) STRICT;

        -- "Which trick has gone longest without a callback" is the draw, and it
        -- reads this column.
        CREATE INDEX trick_round_callback ON trick_round (callback_id, date);
        """,
    ),
    (
        16,
        """
        -- Every time the quick-add box was told it guessed the wrong calendar.
        --
        -- This table is the training set that the account's own history cannot
        -- provide. The history is free but noisy: `Meals` holds "Learn Python"
        -- and "Schedule Week", `Homework` holds six birthdays and "do taxes",
        -- so a model fitted on it alone learns filing habits that are not
        -- really habits. A correction is the one label that was given
        -- deliberately, about a phrasing that actually gets typed, so these
        -- rows carry more weight in the fit than the history does.
        --
        -- `predicted` is kept alongside `chosen` rather than being overwritten
        -- by it: the pair is the only record of whether the classifier is
        -- getting better, and a table of right answers with the wrong ones
        -- discarded cannot answer that.
        CREATE TABLE calendar_correction (
            id          INTEGER PRIMARY KEY,
            created     TEXT    NOT NULL
                                CHECK (created IS strftime('%Y-%m-%dT%H:%M:%S', created)),
            -- What was typed, minus the date and time -- the same string the
            -- classifier saw, so a row can be replayed exactly.
            text        TEXT    NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
            predicted   TEXT,
            chosen      TEXT    NOT NULL CHECK (length(chosen) BETWEEN 1 AND 200),
            source      TEXT    NOT NULL
                                CHECK (source IN ('rule', 'model', 'correction', 'fallback'))
        ) STRICT;

        -- The fit reads the whole table on every retrain, newest first.
        CREATE INDEX calendar_correction_created ON calendar_correction (created);
        """,
    ),
    (
        17,
        """
        -- The health tab becomes a training log, because the watch changed and
        -- the question changed with it. Two numbers on two charts is not
        -- something you can act on; "your load is 60% of your four-week norm"
        -- is.
        --
        -- `metric` is part of the table definition, so widening it is a rebuild
        -- rather than an ALTER -- the same dance rating_event has done twice.
        --
        -- `source` is not decoration. It carries the one rule that keeps a
        -- later import from being destructive: a hand-typed row is never
        -- overwritten by a sync. Without it, correcting a bad sleep reading
        -- means correcting it again tomorrow, and the morning after that.
        CREATE TABLE health_entry_v2 (
            metric  TEXT NOT NULL CHECK (metric IN (
                        'weight', 'sleep_hours', 'time_in_bed',
                        'sleep_score', 'hrv', 'resting_hr', 'body_battery')),
            date    TEXT NOT NULL
                         CHECK (date IS strftime('%Y-%m-%d', date)),
            value   REAL NOT NULL CHECK (value > 0),
            source  TEXT NOT NULL DEFAULT 'manual'
                         CHECK (source IN ('manual', 'garmin')),
            PRIMARY KEY (metric, date)     -- find-then-mutate becomes UPSERT
        ) STRICT;

        -- `sleep` becomes `sleep_score`. It always was the score -- the panel
        -- that wrote it was labelled "sleep score" and charted a 0-100 number
        -- -- so this is a rename, and the rows carry across. The name is
        -- changed because `sleep_hours` now sits beside it, and two columns
        -- where one is called "sleep" and the other "sleep hours" is an
        -- invitation to put hours in the wrong one.
        INSERT INTO health_entry_v2 (metric, date, value, source)
            SELECT CASE metric WHEN 'sleep' THEN 'sleep_score' ELSE metric END,
                   date, value, 'manual'
              FROM health_entry;

        DROP TABLE health_entry;
        ALTER TABLE health_entry_v2 RENAME TO health_entry;

        -- The morning questionnaire: the Hooper index plus motivation.
        --
        -- Every item runs 1 = worst, 5 = best, INCLUDING the three published
        -- the other way round (fatigue, soreness and stress are normally
        -- 1 = none). Uniform direction is worth diverging from the literature
        -- for: a scale where four items agree and one is inverted is a sign
        -- error waiting to happen, and it would happen silently -- the
        -- composite would still be a plausible number, just wrong. The panel
        -- labels carry the direction so the answer matches the intent.
        CREATE TABLE readiness (
            date           TEXT PRIMARY KEY
                                CHECK (date IS strftime('%Y-%m-%d', date)),
            sleep_quality  INTEGER NOT NULL CHECK (sleep_quality BETWEEN 1 AND 5),
            fatigue        INTEGER NOT NULL CHECK (fatigue       BETWEEN 1 AND 5),
            soreness       INTEGER NOT NULL CHECK (soreness      BETWEEN 1 AND 5),
            stress         INTEGER NOT NULL CHECK (stress        BETWEEN 1 AND 5),
            motivation     INTEGER NOT NULL CHECK (motivation    BETWEEN 1 AND 5)
        ) STRICT;

        -- Sessions, and deliberately many per day -- a two-a-day is an
        -- ordinary week in camp, and PRIMARY KEY (date) would have the
        -- evening's sparring quietly replace the morning's run. Load sums over
        -- the day.
        --
        -- rpe x minutes is the point of this table. It is the load metric that
        -- survives contact with a sport the watch cannot read: wrist heart rate
        -- under wraps and gloves is not something a training decision should
        -- rest on.
        CREATE TABLE training_session (
            id       INTEGER PRIMARY KEY,
            date     TEXT NOT NULL
                          CHECK (date IS strftime('%Y-%m-%d', date)),
            kind     TEXT NOT NULL CHECK (kind IN (
                          'boxing', 'sparring', 'roadwork', 'strength',
                          'conditioning', 'other')),
            rpe      INTEGER NOT NULL CHECK (rpe     BETWEEN 1 AND 10),
            minutes  INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 600),
            note     TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 200),
            -- NULL when hand-logged; the import's idempotency key when it is
            -- not, so re-running a sync cannot double-count a session.
            garmin_activity_id INTEGER UNIQUE
        ) STRICT;

        -- Every read here is a window ending today: "the last 28 days".
        CREATE INDEX training_session_date ON training_session (date);
        """,
    ),
    (
        18,
        """
        -- The day splits into two layers: a required core the ring counts, and
        -- everything else, which now pays points instead of being owed.
        --
        -- `bonus` is stored rather than derived because the points come from
        -- *today's* chips. A month from now the client may weigh the optional
        -- half differently, or not offer half of it, and what a given day
        -- actually earned would be unrecoverable -- the same reason `done` and
        -- `total` sit in the row instead of being recomputed from the panels.
        --
        -- Defaulted to 0, which reads every pre-existing row as "core only".
        -- That is not a lie about those days: they were counted under a
        -- denominator that already included the optional work.
        --
        -- No upper CHECK. `total` bounds the required half; the optional half
        -- has no ceiling worth freezing into the schema.
        ALTER TABLE day_completion ADD COLUMN bonus INTEGER NOT NULL DEFAULT 0
            CHECK (bonus >= 0);
        """,
    ),
    (
        19,
        """
        -- Which prescribed block this session answers, or NULL for one logged
        -- freehand. `training.toml` says what the day asked for; this is the
        -- only place the two layers touch.
        --
        -- TEXT and not a foreign key, and that is not laziness: the plan lives
        -- in a file that is hand-edited and regenerated from a spreadsheet, so
        -- there is no table to point at and no referential integrity to be had.
        -- What there is instead is a key shaped `<date>:<token>` -- no ordinal,
        -- no weekday -- so the one edit actually expected (moving the neck
        -- workout to the other end of the day) leaves rows already written
        -- pointing at a key that simply no longer appears. That is correct:
        -- the key is provenance, a record of what the plan said at the time,
        -- not a live pointer into a file that has since changed.
        ALTER TABLE training_session ADD COLUMN plan_key TEXT
            CHECK (plan_key IS NULL OR length(plan_key) BETWEEN 3 AND 64);

        -- One session per prescribed block. Partial, because NULL is the
        -- ordinary case -- freehand logging stays unrestricted, and two-a-days
        -- that answer no plan are still two rows.
        --
        -- This is the guard that makes the widgets idempotent: a card
        -- double-submitted, or resubmitted after a rollover, cannot quietly
        -- log the same practice twice and double its load for the day.
        CREATE UNIQUE INDEX training_session_plan_key
            ON training_session (plan_key) WHERE plan_key IS NOT NULL;
        """,
    ),
    (
        20,
        """
        -- What goes in and what comes out, plus the two scalars the watch can
        -- fill in that the old CHECK had no room for.
        --
        -- `metric` is part of the table definition, so widening it is a rebuild
        -- -- the same dance migrations 2, 6, 9, 10, 12 and 17 did. Every row
        -- carries across verbatim, `source` included, so a hand correction made
        -- before today still outranks tonight's sync afterwards.
        CREATE TABLE health_entry_v3 (
            metric  TEXT NOT NULL CHECK (metric IN (
                        'weight', 'sleep_hours', 'time_in_bed',
                        'sleep_score', 'hrv', 'resting_hr', 'body_battery',
                        'calories_out', 'hydration_ml')),
            date    TEXT NOT NULL
                         CHECK (date IS strftime('%Y-%m-%d', date)),
            value   REAL NOT NULL CHECK (value > 0),
            source  TEXT NOT NULL DEFAULT 'manual'
                         CHECK (source IN ('manual', 'garmin')),
            PRIMARY KEY (metric, date)
        ) STRICT;

        INSERT INTO health_entry_v3 (metric, date, value, source)
            SELECT metric, date, value, source FROM health_entry;

        DROP TABLE health_entry;
        ALTER TABLE health_entry_v3 RENAME TO health_entry;

        -- One row per visit. Many per day by definition, and not a scalar:
        -- the whole signal is in the *pattern* across a day, so an average
        -- would throw away the only thing worth reading.
        --
        -- `hour` and not a timestamp. Rounded to the hour is what can be
        -- answered truthfully from memory thirty seconds later, and a minute
        -- field would invite a precision the log does not have -- as well as
        -- another keystroke, which is the budget this whole feature is built
        -- against. It is the browser's hour, never this process's, for the
        -- same reason `date` is: [Invariant 1].
        --
        -- One table for both kinds rather than two, because every read here
        -- is "what happened today" in time order and two tables would have
        -- every one of them be a UNION. The CHECK at the bottom is what keeps
        -- that from being sloppy: each kind carries exactly its own field and
        -- exactly one of them is ever non-NULL, so there is no row that can
        -- describe the colour of a stool or the solidity of a urination.
        CREATE TABLE bathroom_log (
            id        INTEGER PRIMARY KEY,
            date      TEXT NOT NULL
                           CHECK (date IS strftime('%Y-%m-%d', date)),
            hour      INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            kind      TEXT NOT NULL CHECK (kind IN ('stool', 'urine')),
            solidity  TEXT CHECK (solidity IS NULL
                                  OR solidity IN ('liquid', 'soft', 'solid')),
            color     TEXT CHECK (color IS NULL
                                  OR color IN ('clear', 'light', 'yellow', 'darker')),
            volume    TEXT NOT NULL CHECK (volume IN ('small', 'medium', 'large')),
            CHECK (
                (kind = 'stool' AND solidity IS NOT NULL AND color IS NULL)
             OR (kind = 'urine' AND color IS NOT NULL AND solidity IS NULL)
            )
        ) STRICT;

        CREATE INDEX bathroom_log_date ON bathroom_log (date);

        -- Meals. Same shape and the same reasoning: many a day, an hour rather
        -- than a timestamp, no upsert -- a second lunch is a second row.
        --
        -- `quality` is how *processed* it was, 1 = a burger, 5 = chicken and
        -- rice and something green. Not calories (that is `size`), not
        -- macros, not a diet score. One axis, because it is answered from a
        -- kitchen with one hand.
        CREATE TABLE meal_log (
            id       INTEGER PRIMARY KEY,
            date     TEXT NOT NULL
                          CHECK (date IS strftime('%Y-%m-%d', date)),
            hour     INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            size     TEXT NOT NULL CHECK (size IN ('small', 'medium', 'large')),
            quality  INTEGER NOT NULL CHECK (quality BETWEEN 1 AND 5),
            note     TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 200)
        ) STRICT;

        CREATE INDEX meal_log_date ON meal_log (date);
        """,
    ),
    (
        21,
        """
        -- The todo list. One row per *occurrence*, never per repetition:
        -- "every tuesday" writes twelve rows and twelve Google events, because
        -- `gcalcli add` has no recurrence flag and because deleting one week's
        -- reading has to leave the other weeks standing. `series` ties them
        -- back together for display; it is a grouping key, not a parent row.
        CREATE TABLE todo (
            id          INTEGER PRIMARY KEY,
            created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),

            -- What was typed, before aliases were expanded. Kept so the box
            -- can put a mistaken line back the way it was written rather than
            -- the way it was understood.
            raw         TEXT    NOT NULL,
            title       TEXT    NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            subject     TEXT,   -- the expanded alias, or NULL for a plain task
            calendar    TEXT    NOT NULL,

            due_date    TEXT    NOT NULL
                                CHECK (due_date IS strftime('%Y-%m-%d', due_date)),
            -- NULL together: an all-day item is the normal case and a timed
            -- one is the exception, so the absence of a clock is the default
            -- rather than a sentinel hour.
            start_time  TEXT    CHECK (start_time IS NULL OR length(start_time) = 5),
            end_time    TEXT    CHECK (end_time IS NULL OR length(end_time) = 5),

            series      TEXT,   -- shared by every occurrence of one repetition

            -- The handle on the Google event. `event_id` is decoded out of the
            -- URL that `gcalcli add --details url` prints; either may be NULL
            -- when that decode fails, and the pair being NULL is precisely the
            -- condition under which completing an item cannot delete anything
            -- and says so instead of guessing at a search string.
            event_id    TEXT,
            event_url   TEXT,

            done_at     TEXT,
            -- Whether the Google event is gone. Separate from `done_at`
            -- because the two genuinely come apart: the item is finished the
            -- moment it is ticked, and the delete is a network call that can
            -- fail afterwards without un-finishing it.
            event_deleted INTEGER NOT NULL DEFAULT 0 CHECK (event_deleted IN (0, 1)),

            -- Table-level, and therefore last: SQLite allows no column
            -- definitions after the first table constraint.
            CHECK ((start_time IS NULL) = (end_time IS NULL))
        ) STRICT;

        CREATE INDEX todo_due ON todo (due_date);
        CREATE INDEX todo_open ON todo (done_at, due_date);
        CREATE INDEX todo_series ON todo (series) WHERE series IS NOT NULL;
        """,
    ),
    (
        22,
        """
        -- The spelling tiers were renamed: everyday/tricky/nasty/brutal became
        -- easy/medium/difficult/impossible. The names were always arbitrary
        -- labels on four fixed anchors, so nothing about the scale moves --
        -- but the old names are written into two places that outlive
        -- config.toml, and both have to follow or the draw quietly breaks.
        --
        -- `spelling_seen.tier` is the one that would break it. The draw fills
        -- each rung from `[w for w in pool if w.tier == rung]` and then reads
        -- this table for cooldowns; a pool relabelled `easy` against a history
        -- still saying `everyday` is not an error, it is every word looking
        -- never-seen, which would re-ask the whole pool from the top.
        UPDATE spelling_seen SET tier = 'easy'       WHERE tier = 'everyday';
        UPDATE spelling_seen SET tier = 'medium'     WHERE tier = 'tricky';
        UPDATE spelling_seen SET tier = 'difficult'  WHERE tier = 'nasty';
        UPDATE spelling_seen SET tier = 'impossible' WHERE tier = 'brutal';

        -- `spelling_round.words` is the drawn list frozen as JSON, and it is
        -- frozen precisely so a round goes on being scored as it was drawn.
        -- The anchor travels in that JSON beside the tier, so the rewrite here
        -- is cosmetic -- it keeps a finished round from displaying a tier name
        -- that no longer exists anywhere else.
        UPDATE spelling_round SET words =
            replace(replace(replace(replace(words,
                '"everyday"', '"easy"'),
                '"tricky"',   '"medium"'),
                '"nasty"',    '"difficult"'),
                '"brutal"',   '"impossible"');
        """,
    ),
    (
        23,
        """
        -- The investigation pool: things to look into, drawn one a day.
        --
        -- The class hands out a list of them; this is where a list lives until
        -- a day picks something off it. One row per topic, and the row outlives
        -- the day that drew it: `used_on` is set when the write-up is graded,
        -- not when the topic is drawn. That is the whole of the "returns to the
        -- pool" rule -- a day that draws and then writes nothing leaves
        -- `used_on` NULL, so tomorrow's draw sees the topic again and there is
        -- nothing to reconcile at midnight. Compare `debate_session`, which
        -- needed a lapse sweep precisely because it recorded the claim on the
        -- day rather than leaving the pool alone.
        CREATE TABLE investigation (
            id         INTEGER PRIMARY KEY,
            added_on   TEXT NOT NULL
                            CHECK (added_on IS strftime('%Y-%m-%d', added_on)),
            topic      TEXT NOT NULL CHECK (length(topic) BETWEEN 3 AND 300),

            -- Investigated and graded. NULL means still in the pool.
            used_on    TEXT CHECK (used_on IS NULL
                                   OR used_on IS strftime('%Y-%m-%d', used_on)),

            -- Struck off by hand: gone stale, superseded by a later list, or
            -- simply not worth a day. Deliberately not the same column as
            -- `used_on` -- the two say opposite things about whether the topic
            -- was ever looked into, and collapsing them would make the pool's
            -- own history a lie.
            cleared_on TEXT CHECK (cleared_on IS NULL
                                   OR cleared_on IS strftime('%Y-%m-%d', cleared_on))
        ) STRICT;

        -- "Open" is read by the draw, counted by the panel and checked against
        -- by the paste box, so the predicate is written once here rather than
        -- three times over in Python.
        CREATE INDEX investigation_pool ON investigation (id)
            WHERE used_on IS NULL AND cleared_on IS NULL;

        -- Case-folded, and scoped to the open pool. Pasting Monday's list again
        -- on Tuesday should be a no-op, but a topic investigated in September
        -- may fairly come round again in November -- so the constraint has to
        -- lapse when the row does.
        CREATE UNIQUE INDEX investigation_open_topic ON investigation (lower(topic))
            WHERE used_on IS NULL AND cleared_on IS NULL;

        -- One draw a day, keyed by the date, so a reload cannot reroll it --
        -- the contract `theorem_draw` and `debate_session` already hold.
        CREATE TABLE investigation_day (
            date             TEXT PRIMARY KEY
                                  CHECK (date IS strftime('%Y-%m-%d', date)),
            investigation_id INTEGER NOT NULL REFERENCES investigation (id),
            drawn_at         TEXT NOT NULL
                                  DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;
        """,
    ),
    (
        24,
        """
        -- Where the write-up for a topic lives, relative to [paths].
        -- investigations.
        --
        -- On the topic, not on the day, and that is the whole point. A topic
        -- drawn on Tuesday and left unwritten goes back in the pool; when it
        -- comes round again a fortnight later the paragraphs started on
        -- Tuesday are still in the file and the editor opens on them. Keying
        -- the file by date would have made that a new empty buffer.
        ALTER TABLE investigation ADD COLUMN path TEXT;

        -- What was submitted that day, and when.
        --
        -- A snapshot, deliberately duplicating the file. The file goes on
        -- being editable forever -- it is a file -- and a grade has to stay
        -- attached to the text that earned it, so this column is what the
        -- prompt quotes and what the ballot answers. The file is the source;
        -- this is the submission.
        ALTER TABLE investigation_day ADD COLUMN write_up TEXT;
        ALTER TABLE investigation_day ADD COLUMN written_at TEXT;
        """,
    ),
    (
        25,
        """
        -- A fourth rated track. SQLite cannot widen a CHECK in place, so the
        -- whole table is rebuilt -- the same dance migrations 9, 14, 17, 19 and
        -- 22 did, and the reason `rating_event` is on its seventh name.
        --
        -- `investigate` is its own track rather than a second area of `debate`.
        -- Researching a claim and arguing one are different jobs; sharing a
        -- track would pool their `n`, so a year of debates would make the
        -- investigation rating confident about evidence it never saw.
        CREATE TABLE rating_event_v7 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL
                                   CHECK (track IN ('math', 'chess', 'debate',
                                                    'spelling', 'investigate')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed', 'late', 'unlapsed',
                                                         'theorem')),
            area           TEXT,
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v7
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance, area)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance, area
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v7 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);
        CREATE INDEX rating_event_area ON rating_event (track, area, id);
        CREATE INDEX rating_event_date ON rating_event (track, date);

        -- The graded ballot, as JSON, plus the number it was scored at.
        --
        -- `score` is stored rather than recomputed from `ballot` because it is
        -- what the rating event was calculated from. The rubric is editable and
        -- adding a sixth line would silently rewrite what every past day
        -- scored, which would make the rating history disagree with itself.
        ALTER TABLE investigation_day ADD COLUMN ballot TEXT;
        ALTER TABLE investigation_day ADD COLUMN score REAL
            CHECK (score IS NULL OR score BETWEEN 0.0 AND 1.0);

        -- Which subject folder the write-up was filed under. Also the rating
        -- `area`, exactly as a debate issue slug was both a bucket and a
        -- filename -- one string, so the two cannot drift apart.
        ALTER TABLE investigation ADD COLUMN folder TEXT;
        """,
    ),
    (
        26,
        """
        -- The daily debate, removed. It shipped, it was never used once, and
        -- the investigation replaced the tab it lived on.
        --
        -- Checked before writing this: `debate_session`, `debate_fact` and
        -- `debate_reading` were all empty and `rating_event` held no row on the
        -- track. So this drops nothing that was ever recorded -- which is the
        -- only reason it is a DROP rather than a rename to `_old`.
        --
        -- The argument deck stays. It is `theorem_card`/`theorem_draw` with
        -- `deck = 'argument'`, it has sixteen seeded cards, and it was only
        -- ever *fed* by the debate ballot -- the investigation's ballot names
        -- reasoning moves too, so the panel keeps its one growth path.
        DROP TABLE debate_fact;
        DROP TABLE debate_reading;
        DROP TABLE debate_session;

        -- Its recalls move to the investigate track, where the deck's own
        -- rating now lives. Empty in practice, and written anyway: a migration
        -- that is correct only because a table happened to be empty is one
        -- that silently loses data on any other machine.
        UPDATE rating_event SET track = 'investigate'
         WHERE track = 'debate' AND area = 'argument-patterns';

        -- Anything still on the track is a debate result, and there is nothing
        -- left that could read it.
        DELETE FROM rating_event WHERE track = 'debate';

        -- And the track leaves the CHECK. Same rebuild as migration 25, one
        -- name later.
        CREATE TABLE rating_event_v8 (
            id             INTEGER PRIMARY KEY,
            track          TEXT    NOT NULL
                                   CHECK (track IN ('math', 'chess',
                                                    'spelling', 'investigate')),
            date           TEXT    NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            ref            TEXT    NOT NULL,
            opponent       INTEGER NOT NULL CHECK (opponent BETWEEN 100 AND 4000),
            score          REAL    NOT NULL CHECK (score BETWEEN 0.0 AND 1.0),
            k              INTEGER NOT NULL CHECK (k >= 1),
            rating_before  INTEGER,
            rating_after   INTEGER,
            provenance     TEXT    NOT NULL DEFAULT 'measured'
                                   CHECK (provenance IN ('measured', 'reconstructed',
                                                         'lapsed', 'late', 'unlapsed',
                                                         'theorem')),
            area           TEXT,
            CHECK ((rating_before IS NULL) = (rating_after IS NULL)),
            CHECK ((rating_after IS NULL) = (provenance = 'reconstructed'))
        ) STRICT;

        INSERT INTO rating_event_v8
            (id, track, date, ref, opponent, score, k,
             rating_before, rating_after, provenance, area)
        SELECT id, track, date, ref, opponent, score, k,
               rating_before, rating_after, provenance, area
        FROM rating_event;

        DROP TABLE rating_event;
        ALTER TABLE rating_event_v8 RENAME TO rating_event;
        CREATE INDEX rating_event_track_id ON rating_event (track, id);
        CREATE INDEX rating_event_area ON rating_event (track, area, id);
        CREATE INDEX rating_event_date ON rating_event (track, date);
        """,
    ),
    (
        27,
        """
        -- What you drank, in drinks. One row per drink, like the two logs
        -- beside it and for the same reason: the whole signal is the pattern
        -- across a day, and a daily total would throw away the fact that all
        -- of it arrived after six.
        --
        -- `amount` is the one field in this schema that is a typed number
        -- rather than a bucket, and the exception is deliberate. `size` and
        -- `volume` are buckets because nobody knows how big their lunch was;
        -- a bottle has its ounces printed on the side, so the honest answer is
        -- a number and bucketing it would be discarding precision that was
        -- free.
        --
        -- The unit is a drink -- twelve ounces of it -- and *not* millilitres,
        -- because one of the five kinds does not convert. For alcohol the unit
        -- is a standard drink: a shot and a beer are both 1, and they are not
        -- the same volume of liquid. One column cannot be both, so it holds the
        -- count and `health.DRINK_ML` does the conversion for the four kinds
        -- where a volume means anything -- in one place, named, where it can be
        -- argued with. The same treatment `MEAL_KCAL` gets, for the same
        -- reason.
        --
        -- The ceiling is 20 rather than absent, and it is a fat-finger guard
        -- rather than a judgement: twenty in one entry is a decimal point in
        -- the wrong place, and a row reading 150 would quietly move every
        -- weekly mean this table feeds for a month.
        CREATE TABLE drink_log (
            id      INTEGER PRIMARY KEY,
            date    TEXT NOT NULL
                         CHECK (date IS strftime('%Y-%m-%d', date)),
            hour    INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            kind    TEXT NOT NULL CHECK (kind IN (
                        'water', 'electrolyte', 'gatorade', 'coffee', 'alcohol')),
            amount  REAL NOT NULL CHECK (amount > 0 AND amount <= 20)
        ) STRICT;

        CREATE INDEX drink_log_date ON drink_log (date);
        """,
    ),
    (
        28,
        """
        -- Work that is owed but not on a day. "fix the coffee table" is a real
        -- item and the box refused it outright: every row in this table
        -- mirrored a Google event, an event has to happen somewhere, so
        -- `due_date` was NOT NULL and a line without a day was an error.
        --
        -- An undated row mirrors nothing. There is no event, therefore no
        -- calendar it was filed to and no handle to delete it by, and
        -- `event_deleted` is 1 from the moment it is written because there has
        -- never been anything of it in Google to take down. That is the whole
        -- of the last CHECK below, and it is what keeps "undated" from drifting
        -- into meaning "dated, but we lost the date": a row with no day is one
        -- this dashboard owns outright, and the constraint says so.
        --
        -- SQLite cannot drop a NOT NULL in place, so the table is rebuilt and
        -- copied. Dropping the old one takes its three indexes with it, which
        -- is why they are recreated here under the same names.
        CREATE TABLE todo_rebuilt (
            id          INTEGER PRIMARY KEY,
            created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            raw         TEXT    NOT NULL,
            title       TEXT    NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            subject     TEXT,
            calendar    TEXT,

            due_date    TEXT    CHECK (due_date IS NULL
                                       OR due_date IS strftime('%Y-%m-%d', due_date)),
            start_time  TEXT    CHECK (start_time IS NULL OR length(start_time) = 5),
            end_time    TEXT    CHECK (end_time IS NULL OR length(end_time) = 5),

            series      TEXT,
            event_id    TEXT,
            event_url   TEXT,

            done_at     TEXT,
            event_deleted INTEGER NOT NULL DEFAULT 0 CHECK (event_deleted IN (0, 1)),

            CHECK ((start_time IS NULL) = (end_time IS NULL)),
            -- No day means no event, and everything that follows from that.
            CHECK (due_date IS NOT NULL
                   OR (calendar IS NULL AND event_id IS NULL
                       AND event_url IS NULL AND event_deleted = 1))
        ) STRICT;

        INSERT INTO todo_rebuilt
            SELECT id, created_at, raw, title, subject, calendar, due_date,
                   start_time, end_time, series, event_id, event_url,
                   done_at, event_deleted
              FROM todo;

        DROP TABLE todo;
        ALTER TABLE todo_rebuilt RENAME TO todo;

        CREATE INDEX todo_due ON todo (due_date);
        CREATE INDEX todo_open ON todo (done_at, due_date);
        CREATE INDEX todo_series ON todo (series) WHERE series IS NOT NULL;
        """,
    ),
    (
        29,
        """
        -- The week gets a shape: two calibrated days, four proof days out of
        -- one textbook, one day of reading. See [math.week] in config.toml for
        -- why -- in short, a ladder centred on the rating and served at its
        -- nearest rung is a thermostat, and it had converged on a single tier.
        --
        -- Three things the old schema cannot express, and one new table.

        -- 1. A problem is now either a numeric answer or a proof, and the row
        --    has to remember which. Not derived from the date: [math.week] is
        --    editable, so a reconstruction would silently change what a past
        --    problem *was* the next time the week is rearranged -- exactly the
        --    argument that froze `topic` and `area` onto the row already.
        ALTER TABLE math_problem ADD COLUMN kind TEXT NOT NULL DEFAULT 'compute'
            CHECK (kind IN ('compute', 'proof'));

        -- `answer` stays NOT NULL and holds the book's solution sketch for a
        -- proof. That is not a workaround for the constraint: the column has
        -- always meant "what you were supposed to produce", and for a proof
        -- that is an argument rather than an integer. It is also what makes
        -- the archive worth reading back.

        -- 2. The rubric: three or four checkpoints, written from the book's
        --    printed solution, against which `partial` means something. JSON,
        --    and NULL on every compute problem -- there is nothing to itemise
        --    about 137.
        ALTER TABLE math_problem ADD COLUMN rubric TEXT;

        -- 3. Where in the book it is -- "2.2.4 Viete's Relations, p. 70". The
        --    `source` string ("P&B 199") is the unique key and the do-not-repeat
        --    handle; this is the human-readable pointer, kept so the panel can
        --    say where to go and read around it.
        ALTER TABLE math_problem ADD COLUMN location TEXT;

        -- The attempt gains a day counter and two states. `carried` is day one
        -- of the two-day problem: unscored and unrated, because the result
        -- lands once, on day two. That breaks the old
        -- "open iff unscored" invariant, which becomes "open or carried iff
        -- unscored" -- and SQLite cannot alter a CHECK in place, so the table
        -- is rebuilt exactly as migration 2 rebuilt it.
        CREATE TABLE math_attempt_v3 (
            date            TEXT    PRIMARY KEY
                                    CHECK (date IS strftime('%Y-%m-%d', date)),
            problem_id      INTEGER NOT NULL REFERENCES math_problem (id),

            day             INTEGER NOT NULL DEFAULT 1 CHECK (day IN (1, 2)),
            -- Which day of a two-day problem this row is. Two rows point at
            -- one problem and only the second is rated. A single attempt
            -- spanning two dates was the alternative and it loses the thing
            -- the date PK buys: "what did I do on the 14th" stays one lookup.

            hints_revealed  INTEGER NOT NULL DEFAULT 0
                                    CHECK (hints_revealed BETWEEN 0 AND 3),
            status          TEXT    NOT NULL DEFAULT 'open'
                                    CHECK (status IN ('open', 'carried', 'solved',
                                                      'partial', 'failed', 'lapsed')),
            score           REAL    CHECK (score IS NULL OR score BETWEEN 0.0 AND 1.0),
            minutes         INTEGER CHECK (minutes IS NULL
                                           OR minutes BETWEEN 1 AND 1440),

            rubric_hit      TEXT,
            -- Which checkpoints you ticked, as JSON booleans. What keeps
            -- `partial` from being a mood: the claim is itemised against the
            -- book's own solution rather than being a button you pressed.

            CHECK ((status IN ('open', 'carried')) = (score IS NULL))
        ) STRICT;

        INSERT INTO math_attempt_v3
            (date, problem_id, hints_revealed, status, score, minutes)
        SELECT date, problem_id, hints_revealed, status, score, minutes
          FROM math_attempt;

        DROP TABLE math_attempt;
        ALTER TABLE math_attempt_v3 RENAME TO math_attempt;

        -- Sunday. Read, and do many easy problems.
        --
        -- Deliberately not a `math_problem` with a funny kind, and deliberately
        -- unrated. Drilling fifteen easy exercises is a different act from
        -- solving one hard problem, and folding it into the rating that decides
        -- Monday's tier would corrupt the one number this is all pitched
        -- against. It ticks the day and moves nothing.
        CREATE TABLE study_plan (
            date         TEXT    PRIMARY KEY
                                 CHECK (date IS strftime('%Y-%m-%d', date)),
            topic        TEXT    NOT NULL,
            book         TEXT    NOT NULL,
            segments     TEXT    NOT NULL,   -- JSON, as generated; immutable
            done         TEXT    NOT NULL DEFAULT '[]',   -- JSON: indices done
            skipped      TEXT    NOT NULL DEFAULT '[]',   -- JSON: {index, reason}
            model        TEXT    NOT NULL,
            generated_at TEXT    NOT NULL
        ) STRICT;

        -- `skipped` carries a reason and that is the whole point of the table
        -- being written back to rather than being a file. Three half-hours are
        -- generated and one or two are expected; which one you skipped, and
        -- whether it was "knew it" or "no time", is what stops next month's
        -- plan opening with the same introduction.
        """,
    ),
    (
        30,
        """
        -- The piano panel was the one cell on `dailies` with nothing to
        -- report. It drew the day's scale and chord, you played them or you
        -- did not, and the card looked identical either way -- which is
        -- exactly the state the gold border exists to distinguish.
        --
        -- A row per day and nothing else in it. There is no rating here and
        -- there should not be: what a scale is worth practising against is
        -- whether you sat down, and a self-graded number on top of that is a
        -- number about your mood. Absent means not practised, so unticking is
        -- a DELETE and the table never holds a false.
        CREATE TABLE piano_practice (
            date       TEXT PRIMARY KEY
                            CHECK (date IS strftime('%Y-%m-%d', date)),
            logged_at  TEXT NOT NULL
                            DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ) STRICT;
        """,
    ),
    (
        31,
        """
        -- Four more scalars: three the watch already knows and one nothing but
        -- a tape measure can supply.
        --
        -- `metric` is part of the table definition, so widening it is a rebuild
        -- -- migrations 2, 6, 9, 10, 12, 17 and 20 did the same dance. Every
        -- row carries across verbatim, `source` included, so a hand correction
        -- made before today still outranks tonight's sync afterwards.
        --
        -- `hydration_ml` stays in the list. Nothing writes to it any more --
        -- `sweat_loss_ml` is what the panel reads now -- but the rows already
        -- in it are true readings of the days they describe, and a CHECK that
        -- refused them would make the old series unwritable rather than merely
        -- unused. A metric is retired by ceasing to read it, never by making
        -- its own history illegal.
        CREATE TABLE health_entry_v4 (
            metric  TEXT NOT NULL CHECK (metric IN (
                        'weight', 'sleep_hours', 'time_in_bed',
                        'sleep_score', 'hrv', 'resting_hr', 'body_battery',
                        'calories_out', 'hydration_ml',
                        'stress', 'vo2max', 'sweat_loss_ml', 'vert_jump')),
            date    TEXT NOT NULL
                         CHECK (date IS strftime('%Y-%m-%d', date)),
            value   REAL NOT NULL CHECK (value > 0),
            source  TEXT NOT NULL DEFAULT 'manual'
                         CHECK (source IN ('manual', 'garmin')),
            PRIMARY KEY (metric, date)
        ) STRICT;

        INSERT INTO health_entry_v4 (metric, date, value, source)
            SELECT metric, date, value, source FROM health_entry;

        DROP TABLE health_entry;
        ALTER TABLE health_entry_v4 RENAME TO health_entry;
        """,
    ),
    (
        32,
        """
        -- A drink stops being one of five kinds and becomes a set of tags.
        --
        -- The old column made every drink pick exactly one word, and the drinks
        -- actually drunk here do not have one word: coffee with sugar in it is
        -- both, and it was being filed as `coffee` because that is the answer
        -- the thumb reaches first. The sugar went unrecorded, and the whole
        -- point of separating sugar out was to count it.
        --
        -- `water` does not survive the move and it is not lost. Every row in
        -- this table is water with something in it, so `water` was the one
        -- value true of all of them -- as a tag it would be on every row and
        -- would separate nothing. A plain glass is a row with no tags at all,
        -- which is the same claim the old `water` made, said by the absence
        -- rather than by a word.
        --
        -- `gatorade` does not survive either, and this is the migration's one
        -- opinion: it was `electrolyte` plus `sugar` from the day it was
        -- defined -- the sugar was the entire difference between it and
        -- electrolyte water, which is why a Gatorade Zero was always filed as
        -- `electrolyte` -- so every gatorade row gets both tags and the series
        -- stays comparable across the change. Keeping the word as well would
        -- leave two spellings of one drink free to disagree.
        --
        -- A separate table rather than a delimited column, because a set in a
        -- string is a set the database cannot check: the CHECK below is the
        -- same guarantee the old `kind IN (...)` gave, and the primary key is
        -- what stops one drink carrying `sugar` twice. ON DELETE CASCADE means
        -- `delete_drink` stays the one-line delete it was.
        --
        -- Old table renamed rather than copied-from-in-place because the new
        -- one has to exist under the final name *before* `drink_tag`
        -- references it -- a foreign key written against a name that is about
        -- to change is a foreign key to argue with later.
        ALTER TABLE drink_log RENAME TO drink_log_kinded;
        DROP INDEX drink_log_date;

        CREATE TABLE drink_log (
            id      INTEGER PRIMARY KEY,
            date    TEXT NOT NULL
                         CHECK (date IS strftime('%Y-%m-%d', date)),
            hour    INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            amount  REAL NOT NULL CHECK (amount > 0 AND amount <= 20)
        ) STRICT;

        CREATE INDEX drink_log_date ON drink_log (date);

        -- Ids are carried across rather than reassigned: the tags below are
        -- inserted against them, and a row on screen is deleted by the id the
        -- panel is already holding.
        INSERT INTO drink_log (id, date, hour, amount)
            SELECT id, date, hour, amount FROM drink_log_kinded;

        CREATE TABLE drink_tag (
            drink_id  INTEGER NOT NULL REFERENCES drink_log (id) ON DELETE CASCADE,
            tag       TEXT NOT NULL CHECK (tag IN (
                          'milk', 'sugar', 'electrolyte', 'coffee', 'alcohol')),
            PRIMARY KEY (drink_id, tag)
        ) STRICT;

        INSERT INTO drink_tag (drink_id, tag)
            SELECT id, kind FROM drink_log_kinded
                WHERE kind IN ('electrolyte', 'coffee', 'alcohol')
            UNION ALL
            SELECT id, 'electrolyte' FROM drink_log_kinded WHERE kind = 'gatorade'
            UNION ALL
            SELECT id, 'sugar' FROM drink_log_kinded WHERE kind = 'gatorade';

        DROP TABLE drink_log_kinded;
        """,
    ),
    (
        33,
        """
        -- One more level of detail on all three logs, and one line drawn
        -- through the middle of it that the rest of this migration follows.
        --
        -- **Composition is CHECKed here; identity is not.**
        --
        -- A tag or a flag is composition: something summed, averaged or
        -- scored. `day_fluid_ml` adds up everything not alcoholic,
        -- `caffeine_mean` averages what is caffeinated, the meal count skips
        -- what is flagged a snack. A closed vocabulary is the whole point --
        -- a value outside it is a row that would be silently missed by a sum,
        -- which is the failure mode a CHECK exists to prevent.
        --
        -- A name, a preset or a focus is identity: what the thing *was*.
        -- Nothing sums it and nothing may (see `DrinkName`). It is grouped by
        -- and read back, and its vocabulary is a list of what he actually eats
        -- drinks and does, which is a list that gets edited. Freezing that
        -- into the schema would mean a migration to add a food -- so these get
        -- the treatment `plan_key` got in migration 19 and for the reason
        -- stated there: a length CHECK, and the real vocabulary enforced at
        -- the request boundary, where widening it is an edit rather than a
        -- rebuild of a table with two years of rows in it.
        --
        -- The cost of that choice is honest and worth stating: a value the
        -- boundary would have refused can still be written by hand with
        -- `sqlite3`. So could a `plan_key` that matches nothing. Both are
        -- provenance rather than arithmetic, and neither can make a number
        -- wrong.

        -- Tags first, because it is the one table here that has to be rebuilt.
        -- `carbonated` is new and `coffee` becomes `caffeine`; both change the
        -- CHECK, and a CHECK is part of the table definition, so this is the
        -- same dance migrations 2, 6, 9, 10, 12, 17 and 27 did.
        --
        -- The rename is not cosmetic. `coffee` named a drink where every other
        -- tag names a substance, so an energy drink had no way to record that
        -- it was caffeinated -- it was either filed as coffee, which the
        -- caffeine mean then averaged as coffee, or left untagged, which lost
        -- the caffeine entirely. Every existing row carries across with its
        -- meaning intact: a mug of coffee was caffeine before this ran and is
        -- caffeine after it, and `caffeine_mean` returns the same number for
        -- every day already logged.
        ALTER TABLE drink_tag RENAME TO drink_tag_coffee;

        CREATE TABLE drink_tag (
            drink_id  INTEGER NOT NULL REFERENCES drink_log (id) ON DELETE CASCADE,
            tag       TEXT NOT NULL CHECK (tag IN (
                          'milk', 'sugar', 'electrolyte', 'caffeine',
                          'alcohol', 'carbonated')),
            PRIMARY KEY (drink_id, tag)
        ) STRICT;

        INSERT INTO drink_tag (drink_id, tag)
            SELECT drink_id,
                   CASE tag WHEN 'coffee' THEN 'caffeine' ELSE tag END
              FROM drink_tag_coffee;

        DROP TABLE drink_tag_coffee;

        -- What the drink was. NULL is the ordinary answer and means "some
        -- drink with those things in it" -- which is what declining to tap a
        -- name means on the phone, where the row of names only appears at all
        -- once the tags below it make one possible.
        ALTER TABLE drink_log ADD COLUMN name TEXT
            CHECK (name IS NULL OR length(name) BETWEEN 2 AND 64);

        -- What the meal was. Same rule, and the same NULL.
        ALTER TABLE meal_log ADD COLUMN preset TEXT
            CHECK (preset IS NULL OR length(preset) BETWEEN 2 AND 64);

        -- What was in it. A table rather than a column for the reason
        -- migration 27 gave when `drink_tag` was split out: a set in a
        -- delimited string is a set the database cannot check, and the primary
        -- key is what stops one meal carrying `protein` twice.
        --
        -- `snack` is the only one of the four that anything reads today, and
        -- what reads it is the required-tasks count: three logged apples must
        -- not close out "eat three meals". The other three are recorded
        -- against later questions, on the same bet `carbonated` is -- free
        -- now, unrecoverable afterwards.
        CREATE TABLE meal_flag (
            meal_id  INTEGER NOT NULL REFERENCES meal_log (id) ON DELETE CASCADE,
            flag     TEXT NOT NULL CHECK (flag IN (
                         'protein', 'fried', 'snack', 'salty')),
            PRIMARY KEY (meal_id, flag)
        ) STRICT;

        -- What the session was, one level below `kind`.
        --
        -- `kind` is untouched and stays the only thing the load model reads.
        -- This is the dotted leaf of the tree in `SESSION_FOCUS` --
        -- `cardio.steady.run` -- and the mapping there is what keeps the two
        -- from contradicting each other, enforced at the boundary because
        -- SQLite cannot express "this text implies that enum" without hard-
        -- coding the tree the whole point was to keep out of the schema.
        ALTER TABLE training_session ADD COLUMN focus TEXT
            CHECK (focus IS NULL OR length(focus) BETWEEN 3 AND 64);
        """,
    ),
    (
        34,
        """
        -- A sixth kind: `sport`. A game is load nobody prescribed.
        --
        -- Basketball and sand volleyball were going up as `other`, beside the
        -- neck circuit and the mobility work -- twelve-minute accessory pieces
        -- that the load model is entitled to treat as noise. Two hours of sand
        -- is not that, and the bucket it was sharing is the one place the
        -- difference could not be seen. `conditioning` was the other candidate
        -- and is worse: it is the denominator the camp plan's compliance is
        -- measured against, and filling it with work the plan never asked for
        -- makes a week of pickup games look like a week of prescribed
        -- intervals.
        --
        -- Why this is a table rebuild rather than an ALTER: `kind` carries a
        -- CHECK, and SQLite has no way to widen one in place. This is the same
        -- twelve-step dance migration 32 did to `drink_log`, and it is the
        -- reason `focus` one migration ago was deliberately *not* given a CHECK
        -- of its own -- the leaves are a vocabulary that gets edited, and
        -- freezing them into the schema would mean this every time somebody
        -- takes up a new sport. `kind` is different: six words that the load
        -- model reads, that have not moved in a year, and whose sixth is
        -- arriving precisely because the fifth was being made to mean two
        -- things.
        --
        -- Nothing references this table, so the rename is safe. Ids are
        -- carried across rather than reassigned: `plan_key` is unique against
        -- them and the phone deletes a session by the id it is already
        -- holding.
        ALTER TABLE training_session RENAME TO training_session_five;

        CREATE TABLE training_session (
            id       INTEGER PRIMARY KEY,
            date     TEXT NOT NULL
                          CHECK (date IS strftime('%Y-%m-%d', date)),
            kind     TEXT NOT NULL CHECK (kind IN (
                          'boxing', 'sparring', 'roadwork', 'strength',
                          'conditioning', 'sport', 'other')),
            rpe      INTEGER NOT NULL CHECK (rpe     BETWEEN 1 AND 10),
            minutes  INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 600),
            note     TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 200),
            garmin_activity_id INTEGER UNIQUE,
            plan_key TEXT
                     CHECK (plan_key IS NULL OR length(plan_key) BETWEEN 3 AND 64),
            focus    TEXT
                     CHECK (focus IS NULL OR length(focus) BETWEEN 3 AND 64)
        ) STRICT;

        INSERT INTO training_session
                (id, date, kind, rpe, minutes, note,
                 garmin_activity_id, plan_key, focus)
            SELECT id, date, kind, rpe, minutes, note,
                   garmin_activity_id, plan_key, focus
              FROM training_session_five;

        -- Dropped before the indexes are recreated, because dropping a table
        -- takes its indexes with it and both of these want their old names
        -- back.
        DROP TABLE training_session_five;

        CREATE INDEX training_session_date ON training_session (date);
        CREATE UNIQUE INDEX training_session_plan_key
            ON training_session (plan_key) WHERE plan_key IS NOT NULL;
        """,
    ),
    (
        35,
        """
        -- The camp can stop, and then pick up where it left off.
        --
        -- Illness is the case this was built for, and what makes it a table
        -- rather than a hand-edit of `training.toml` is that the obvious edit
        -- is wrong. `camp_week` is `(today - start) // 7`, so moving
        -- `[program].start` renumbers every day already lived: the Tuesday
        -- that asked for UFC stops having asked for it, and a week of
        -- compliance quietly becomes a week of something else. A break is
        -- dated instead, and a day is never inside a break that began after
        -- it -- which is the whole property. History recompiles identically.
        --
        -- `started` is any weekday, because it is the day you stopped. Days
        -- from it forward prescribe nothing until the break closes.
        --
        -- `resumed` is NULL while you are out, and **a Sunday** once it is
        -- set. That is a CHECK rather than a convention. The shift a break
        -- applies is `resumed - the Sunday of started's week`, and
        -- constraining `resumed` to a Sunday is what makes that a whole number
        -- of weeks -- which is what keeps the week index and the weekday
        -- lookup agreeing. A Thursday resume shifts by sixteen days, slides
        -- the week boundary off Sunday, and breaks the invariant
        -- `Program._check` already exists to protect, three weeks later, in a
        -- way nobody would trace.
        --
        -- `resumed` may be in the future, and that is not an edge case: press
        -- resume on a Friday and the camp comes back on the Sunday. Those two
        -- days are still inside the break -- `started <= today < resumed` --
        -- and the shift does not apply until the Sunday arrives. One rule
        -- covers both, so neither needed a special case.
        --
        -- At most one break may be open, enforced by a partial unique index on
        -- an expression rather than in Python: "the camp is paused" is a fact
        -- about the table, and a second open row is not a state any reader
        -- here knows how to answer. Every row in the partial index has the
        -- same expression value, so it holds one row or none.
        CREATE TABLE camp_break (
            id       INTEGER PRIMARY KEY,
            started  TEXT    NOT NULL
                             CHECK (started IS strftime('%Y-%m-%d', started)),
            resumed  TEXT    CHECK (resumed IS NULL OR (
                                 resumed IS strftime('%Y-%m-%d', resumed)
                                 AND strftime('%w', resumed) = '0'
                                 AND resumed > started)),
            -- Required, and as much the point of the table as the dates are.
            -- A camp with a fortnight missing out of it is a thing you read in
            -- February, and "why" is the only part of it you will not be able
            -- to reconstruct from anything else.
            reason   TEXT    NOT NULL CHECK (length(reason) BETWEEN 1 AND 200)
        ) STRICT;

        CREATE UNIQUE INDEX camp_break_open
            ON camp_break ((resumed IS NULL)) WHERE resumed IS NULL;
        """,
    ),
    (
        36,
        """
        -- How well it went, beside how hard it was.
        --
        -- RPE is effort and nothing else: a 7 is a 7 whether you were sharp or
        -- dragging, which is exactly the property that makes it a load metric
        -- and exactly why it cannot answer "is the programming working". Two
        -- sessions at rpe 7 x 50 minutes are the same row in this table and can
        -- be the opposite fortnight, and until now the difference was not
        -- written down anywhere.
        --
        -- 1-5 rather than 1-10, deliberately out of step with `rpe` beside it.
        -- Ten points of resolution on a subjective quality is precision nobody
        -- has -- the readiness table settled this argument already and this is
        -- the same kind of question, so it gets the same scale and the phone
        -- can render it with the same row of five buttons.
        --
        -- Nullable, and that is the whole design rather than a convenience. It
        -- is one more tap at the end of a session in a doorway, and a field
        -- that must be answered is a field that gets answered badly -- the
        -- number you press to make the form submit is worse than no number,
        -- because it looks like a measurement. A session logged without it is
        -- a session whose quality was not asked about, which is a true thing
        -- to record. Every row already in the table is one of those.
        --
        -- ALTER rather than the twelve-step rebuild migrations 33 and 34 did:
        -- this adds a column with a CHECK of its own rather than widening one
        -- that already exists, and SQLite does that in place. The CHECK binds
        -- from here forward, which is all that is being asked of it -- there
        -- are no rows with a quality in them to be checked against.
        ALTER TABLE training_session ADD COLUMN quality INTEGER
            CHECK (quality IS NULL OR quality BETWEEN 1 AND 5);
        """,
    ),
    (
        37,
        """
        -- Three clocks the day was not keeping.
        --
        -- Every time here is `HH:MM` text, local, the browser's -- [Invariant
        -- 1] as it applies to the hour, applied to the minute. Text rather than
        -- minutes-past-midnight so a row read with `sqlite3` says what it
        -- means, and the CHECK is the same round-trip trick every `date` column
        -- uses: strftime hands back exactly its input only when the input was
        -- already a well-formed time. The `< '24:00'` is there because SQLite
        -- reads `24:00` as a time and gives it straight back.
        --
        -- 1. When a session started -- after the warm-up, which is when the
        --    minutes beside it start counting. Nullable in the table because
        --    every session logged before today has none, and a start time
        --    back-filled from nothing is a fabricated one. Required by the
        --    phone, which is the only thing that writes sessions; not by the
        --    request model, because an entry queued on the phone by the build
        --    before this one is still owed delivery, and a 422 is a drop.
        ALTER TABLE training_session ADD COLUMN started TEXT
            CHECK (started IS NULL OR (started IS strftime('%H:%M', started)
                                       AND started < '24:00'));

        -- 2. The minute, on the three quick logs, when it is known. `hour`
        --    stays what every read groups and orders by and is untouched; the
        --    minute is only ever *more* precision on the same row. NULL is the
        --    ordinary answer and means what it always meant -- the hour,
        --    remembered. A minute is written only by the phone's `exact time`
        --    button, which takes both halves off the clock at the tap, so a
        --    non-NULL minute is a claim that the entry was made as it
        --    happened. A minute beside a remembered hour would be a precision
        --    nobody had, which is the thing migration 20 refused.
        ALTER TABLE bathroom_log ADD COLUMN minute INTEGER
            CHECK (minute IS NULL OR minute BETWEEN 0 AND 59);
        ALTER TABLE meal_log ADD COLUMN minute INTEGER
            CHECK (minute IS NULL OR minute BETWEEN 0 AND 59);
        ALTER TABLE drink_log ADD COLUMN minute INTEGER
            CHECK (minute IS NULL OR minute BETWEEN 0 AND 59);

        -- 3. Into bed and out of it, on the morning's check-in -- which dates
        --    the night by the morning it ends, as Garmin does.
        --
        --    Not `health_entry.time_in_bed`, and the difference is the reason
        --    this exists. That series is the *watch's* window, sleep onset to
        --    wake as it detected them, so it can never see the half hour spent
        --    lying there before sleep arrived. This is what you say: when you
        --    lay down and when you got up. The watch's `sleep_hours` against
        --    this is the fraction of the night in bed actually spent asleep.
        --
        --    Two clock times rather than one duration, because bedtime drifting
        --    later across a camp is a thing worth seeing and a duration hides
        --    it. The duration is derived (`Readiness.in_bed_hours`), never
        --    stored beside its inputs. Both or neither, and a CHECK rather
        --    than a convention: half a night is not a row anything can read.
        --    Nullable because every morning before today was answered without
        --    them.
        ALTER TABLE readiness ADD COLUMN bed TEXT
            CHECK (bed IS NULL OR (bed IS strftime('%H:%M', bed) AND bed < '24:00'));
        ALTER TABLE readiness ADD COLUMN woke TEXT
            CHECK ((woke IS NULL) = (bed IS NULL)
                   AND (woke IS NULL OR (woke IS strftime('%H:%M', woke)
                                         AND woke < '24:00')));
        """,
    ),
    (
        38,
        """
        -- The meals he eats, as data rather than as code.
        --
        -- Migration 33 gave the meal log eight presets written by hand, and 38
        -- of the first 57 meals logged named none of them. The menu is a
        -- handful of plates eaten over and over with small variations, and a
        -- list that has to be edited to learn a variation is a list that gets
        -- walked past for "some lunch, large, 4". So the vocabulary lives here
        -- now and grows from what is logged: a name typed on the phone arrives
        -- with the first meal that carries it and is inserted beside it.
        --
        -- What is stored is only what cannot be derived. Whether a name is on
        -- the menu, where it sits and what it fills in are all read off
        -- `meal_log` at request time (`dashboard/menu.py`), so there is no
        -- status column to drift from the rows that decide it.
        --
        -- `slug` is what `meal_log.preset` holds, and is still not a foreign
        -- key -- the identity rule from migration 33, and a rebuild of a table
        -- with a year of meals in it to add one would be all cost. At most one
        -- dot, and the dot is the tree: `chicken_rice.salsa` is a variation of
        -- `chicken_rice`, read off the slug rather than stored beside it.
        --
        -- `label` is the words, and for a variation only its own part: `salsa`,
        -- which the phone draws under its parent.
        --
        -- `given` is the one fact about a name that its meals cannot supply: the
        -- day it was put on the menu without earning its place. Only the eight
        -- below have one. They are on the menu from today, and on the same
        -- terms as everything else from then on -- thirty days uneaten and they
        -- go, which for three of them (never logged) is the point.
        CREATE TABLE meal_name (
            slug   TEXT PRIMARY KEY CHECK (length(slug) BETWEEN 2 AND 64),
            label  TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 64),
            given  TEXT CHECK (given IS NULL OR given IS strftime('%Y-%m-%d', given))
        ) STRICT, WITHOUT ROWID;

        INSERT INTO meal_name (slug, label, given) VALUES
            ('chicken_broccoli_sweet_potato', 'chicken, broccoli, sweet potato',
             '2026-09-23'),
            ('chicken_rice', 'chicken + rice', '2026-09-23'),
            ('scrambled_eggs', 'loaded scrambled eggs', '2026-09-23'),
            ('eating_out', 'eating out', '2026-09-23'),
            ('trail_mix', 'trail mix', '2026-09-23'),
            ('protein_shake', 'protein shake', '2026-09-23'),
            ('banana', 'banana', '2026-09-23'),
            ('apple', 'apple', '2026-09-23');

        -- Belt and braces: every slug already written has a row, whatever the
        -- list above says. The enum made anything else impossible, but a meal
        -- whose name has no row would print as its slug for ever.
        INSERT OR IGNORE INTO meal_name (slug, label)
            SELECT DISTINCT preset, replace(preset, '_', ' ')
            FROM meal_log WHERE preset IS NOT NULL;
        """,
    ),
    (
        39,
        """
        -- How you feel, through the day -- the sixth log.
        --
        -- He asked for it on a tired, malaise-y afternoon: some way to flag
        -- it so that later he could see what it goes with. The morning
        -- check-in could not be it. Its five items are about last night and
        -- the training ahead, and it is answered once, before the day has
        -- happened.
        --
        -- **Two numbers on every row, including the fine ones.** Energy and
        -- mood, 1-5, 5 the good end on both. They are the two axes most mood
        -- research starts from, and they come apart -- wired and miserable,
        -- tired and content. They are required rather than optional because
        -- they are what makes correlation possible at all: a log that only
        -- gets written when something is wrong has no baseline to be wrong
        -- against. The twice-daily pings (`feel_ping`) exist to collect the
        -- fine rows.
        CREATE TABLE feel_log (
            id        INTEGER PRIMARY KEY,
            date      TEXT NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            hour      INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            minute    INTEGER CHECK (minute IS NULL OR minute BETWEEN 0 AND 59),
            energy    INTEGER NOT NULL CHECK (energy BETWEEN 1 AND 5),
            mood      INTEGER NOT NULL CHECK (mood BETWEEN 1 AND 5),
            -- The `other` box: whatever fit none of the words. Identity in
            -- migration 33's sense -- grouped by and read back, never scored
            -- -- so a length CHECK and nothing else.
            note      TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 64),
            -- Whether it was answered from a ping or offered unasked. The two
            -- are different kinds of sample -- one is the baseline, one is the
            -- event -- and an analysis that cannot tell them apart will find
            -- that every feeling you flag was a bad one.
            prompted  INTEGER NOT NULL DEFAULT 0 CHECK (prompted IN (0, 1))
        ) STRICT;

        CREATE INDEX feel_log_date ON feel_log (date);

        -- The words, as a set -- composition, so CHECKed, for migration 33's
        -- reason: every one of them is counted by the lookback. Two kinds of
        -- word share the table and the CHECK below keeps them apart: a *kind*
        -- (what kind of tired, what kind of low) has no severity, and a
        -- *symptom* always has one, 1 to 3. The Jackson scale's 0 is the row
        -- not being here.
        --
        -- What SQLite cannot say across two tables is that a tired-kind needs
        -- energy at 2 or under; `FeelRequest` refuses a body where they
        -- disagree, which is the same arrangement `SessionRequest` has with
        -- `focus` and `kind`.
        CREATE TABLE feel_tag (
            feel_id   INTEGER NOT NULL REFERENCES feel_log (id) ON DELETE CASCADE,
            tag       TEXT NOT NULL CHECK (tag IN (
                          'sleepy', 'drained', 'malaise', 'flat',
                          'down', 'on_edge', 'irritable',
                          'sore_throat', 'stuffy', 'cough', 'feverish', 'achy',
                          'headache', 'shaky', 'dizzy', 'hungry', 'thirsty',
                          'nauseous', 'gut', 'sore', 'hurt', 'foggy')),
            severity  INTEGER CHECK (severity IS NULL OR severity BETWEEN 1 AND 3),
            CHECK ((severity IS NULL) = (tag IN (
                'sleepy', 'drained', 'malaise', 'flat', 'down', 'on_edge', 'irritable'))),
            PRIMARY KEY (feel_id, tag)
        ) STRICT;

        -- The day's pings: which minute each window drew, and whether it went.
        --
        -- Stored rather than recomputed because the minute is random -- drawn
        -- fresh every morning so it cannot be braced for, which is the
        -- standard design for this kind of sampling -- and a restart halfway
        -- through a window must not draw it again. `slot` is the window's
        -- place in `[feel].windows`. Whether a ping was *answered* is not a
        -- column: it is read off `feel_log`, so the two cannot disagree.
        CREATE TABLE feel_ping (
            date  TEXT NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            slot  INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 3),
            due   TEXT NOT NULL CHECK (due IS strftime('%H:%M', due) AND due < '24:00'),
            sent  TEXT CHECK (sent IS NULL OR (sent IS strftime('%H:%M', sent)
                                               AND sent < '24:00')),
            PRIMARY KEY (date, slot)
        ) STRICT, WITHOUT ROWID;

        -- Where to send a ping: one row per phone that said yes.
        --
        -- The three strings a browser's `PushSubscription` hands over, stored
        -- as given. `origin` is the page it came from, and it is kept because
        -- the push service wants a contact claim in every request and the
        -- app's own https address is the honest one to give it.
        CREATE TABLE push_subscription (
            endpoint  TEXT PRIMARY KEY CHECK (length(endpoint) BETWEEN 10 AND 2048),
            p256dh    TEXT NOT NULL CHECK (length(p256dh) BETWEEN 10 AND 256),
            auth      TEXT NOT NULL CHECK (length(auth) BETWEEN 4 AND 64),
            origin    TEXT CHECK (origin IS NULL OR length(origin) <= 256),
            added     TEXT NOT NULL CHECK (added IS strftime('%Y-%m-%d', added))
        ) STRICT, WITHOUT ROWID;
        """,
    ),
    (
        40,
        """
        -- What was lifted: one row per line of a workout table, as done.
        --
        -- He asked to see the day's workout on the phone and to log the PDF's
        -- "Done" column as he goes. A child of `training_session` rather than
        -- a table of its own days, because a lift is part of a session --
        -- the session carries the RPE and minutes the load model reads, and
        -- this carries what the bar weighed. Deleting the session takes its
        -- lifts with it.
        --
        -- `lift` is an id from `workouts.toml` (`back_squat`), identity in
        -- migration 33's sense: boundary-validated for shape, never CHECKed
        -- against a list, because the file is edited and the rows are not.
        --
        -- Three shapes, told apart by which columns are set: a lift is
        -- weight x sets x reps, a hold is seconds x sets, and a bodyweight
        -- move (a Nordic) is sets x reps with no weight. A weighted pull-up's
        -- weight is the weight added.
        CREATE TABLE lift_log (
            id          INTEGER PRIMARY KEY,
            session_id  INTEGER NOT NULL REFERENCES training_session (id) ON DELETE CASCADE,
            lift        TEXT NOT NULL CHECK (length(lift) BETWEEN 2 AND 32),
            sets        INTEGER NOT NULL CHECK (sets BETWEEN 1 AND 20),
            reps        INTEGER CHECK (reps IS NULL OR reps BETWEEN 1 AND 100),
            seconds     INTEGER CHECK (seconds IS NULL OR seconds BETWEEN 1 AND 600),
            weight      REAL CHECK (weight IS NULL OR weight BETWEEN 0 AND 1500),
            CHECK ((reps IS NULL) <> (seconds IS NULL)),
            CHECK (seconds IS NULL OR weight IS NULL),
            UNIQUE (session_id, lift)
        ) STRICT;

        -- "Last time" is looked up by lift, newest first.
        CREATE INDEX lift_log_lift ON lift_log (lift);
        """,
    ),
    (
        41,
        """
        -- The meal nudges that went out: one row per nudge sent.
        --
        -- Asked for 2026-11-17, once the feel pings showed he answers a
        -- notification. Unlike `feel_ping` nothing is drawn -- a meal nudge
        -- goes at a fixed minute from `[[feel.meals]]` -- so the only fact
        -- worth keeping is that it went, which is what stops a restart from
        -- sending it twice. `slot` is its place in that list. Whether it was
        -- answered is read off `meal_log`, as a feel ping's is off `feel_log`.
        CREATE TABLE meal_ping (
            date  TEXT NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            slot  INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 5),
            sent  TEXT NOT NULL CHECK (sent IS strftime('%H:%M', sent) AND sent < '24:00'),
            PRIMARY KEY (date, slot)
        ) STRICT, WITHOUT ROWID;
        """,
    ),
    (
        42,
        """
        -- What the watch recorded: one row per Garmin activity.
        --
        -- He starts an activity on the Forerunner for lifts, runs and HIIT
        -- and types nothing into it, so until now everything it measured --
        -- the clock, the heart rate, and since the 165's Self Evaluation
        -- prompt his own effort and feel -- stopped at Garmin. This is the
        -- *done* layer as the watch saw it, kept apart from
        -- `training_session`, which is the done layer as he logged it. The
        -- two are joined by the column that table has carried since
        -- migration 17, `training_session.garmin_activity_id`, which an
        -- activity fills when it is claimed or matched (`dashboard/
        -- activities.py`). An activity nobody claimed is still a real row:
        -- "recorded, not logged".
        --
        -- `id` is Garmin's own activityId, which makes a re-sync an upsert
        -- and never a second row.
        --
        -- `type` is Garmin's typeKey (`strength_training`, `hiit`,
        -- `indoor_cardio`, `running`), identity in migration 33's sense:
        -- shape-checked, never CHECKed against a list, because the list is
        -- Garmin's and grows.
        --
        -- `rpe` and `feel` are the Self Evaluation answers, converted at the
        -- boundary from Garmin's 10-100 and 0-100 to the 1-10 and 1-5 every
        -- other scale here uses. NULL where he skipped the prompt, or where
        -- the activity profile does not ask.
        --
        -- Heart rate is stored for every activity and read by nothing that
        -- scores. Optical wrist HR under 16 oz gloves is not a measurement a
        -- training decision should rest on, so a boxing session's load stays
        -- rpe x minutes, as migration 17 said it would.
        --
        -- `source` is the provenance of the whole row: `watch` for what the
        -- watch measured, `typed` for an activity entered by hand in Garmin
        -- Connect, whose numbers are somebody's typing and not a sensor.
        CREATE TABLE watch_activity (
            id            INTEGER PRIMARY KEY,
            date          TEXT NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            started       TEXT NOT NULL CHECK (started IS strftime('%H:%M', started)
                                               AND started < '24:00'),
            type          TEXT NOT NULL CHECK (length(type) BETWEEN 1 AND 64),
            seconds       INTEGER NOT NULL CHECK (seconds BETWEEN 1 AND 86400),
            avg_hr        INTEGER CHECK (avg_hr IS NULL OR avg_hr BETWEEN 20 AND 250),
            max_hr        INTEGER CHECK (max_hr IS NULL OR max_hr BETWEEN 20 AND 250),
            calories      INTEGER CHECK (calories IS NULL OR calories BETWEEN 1 AND 10000),
            aerobic_te    REAL CHECK (aerobic_te IS NULL OR aerobic_te BETWEEN 0 AND 5),
            anaerobic_te  REAL CHECK (anaerobic_te IS NULL OR anaerobic_te BETWEEN 0 AND 5),
            rpe           INTEGER CHECK (rpe IS NULL OR rpe BETWEEN 1 AND 10),
            feel          INTEGER CHECK (feel IS NULL OR feel BETWEEN 1 AND 5),
            source        TEXT NOT NULL CHECK (source IN ('watch', 'typed'))
        ) STRICT;

        CREATE INDEX watch_activity_date ON watch_activity (date);

        -- Where a session's two load numbers came from.
        --
        -- A claimed activity supplies minutes and RPE as measured values.
        -- They have to be copied, because both columns are NOT NULL and
        -- rebuilding this table to loosen them is off the table now that
        -- `lift_log` holds a foreign key into it. So the copy says it is one:
        -- `watch` follows the activity on every re-sync, and `typed` is never
        -- touched -- manual outranks garmin, here as in `health_entry`.
        -- Every row already in the table was typed.
        ALTER TABLE training_session ADD COLUMN minutes_source TEXT NOT NULL
            DEFAULT 'typed' CHECK (minutes_source IN ('typed', 'watch'));
        ALTER TABLE training_session ADD COLUMN rpe_source TEXT NOT NULL
            DEFAULT 'typed' CHECK (rpe_source IN ('typed', 'watch'));
        """,
    ),
    (
        43,
        """
        -- What a plate is made of, and what rides on it. Asked for 2026-11-18:
        -- "a usual plate in one tap with modifier taps; not a whole menu", and
        -- real numbers behind the week's fuel.
        --
        -- A plate is a `meal_name` row -- the same slug `meal_log.preset`
        -- holds -- and these are its items, each with grams and macros and
        -- where the numbers came from: `typed` (he wrote or corrected it),
        -- `label` (off a package) or `estimate` (a guess, with a confidence).
        -- A NULL number is "not known", never zero.
        --
        -- His choice: history follows the plate. A meal's numbers are read
        -- through its plate at request time, not copied onto the meal, so
        -- correcting the chicken salad corrects every chicken salad. A plate
        -- that really changed becomes a variation instead. A variation with no
        -- items of its own borrows its parent's, exactly as its fills do.
        --
        -- Foreign keys, unlike `meal_log.preset`: these rows are about the
        -- name row itself, and a renamed slug (a photo meal folded into a
        -- variation) has to carry them along.
        CREATE TABLE plate_item (
            plate       TEXT NOT NULL REFERENCES meal_name (slug)
                            ON DELETE CASCADE ON UPDATE CASCADE,
            position    INTEGER NOT NULL CHECK (position BETWEEN 0 AND 39),
            name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 48),
            grams       REAL CHECK (grams IS NULL OR (grams > 0 AND grams <= 5000)),
            kcal        REAL CHECK (kcal IS NULL OR kcal BETWEEN 0 AND 5000),
            protein     REAL CHECK (protein IS NULL OR protein BETWEEN 0 AND 500),
            carbs       REAL CHECK (carbs IS NULL OR carbs BETWEEN 0 AND 1000),
            fat         REAL CHECK (fat IS NULL OR fat BETWEEN 0 AND 500),
            source      TEXT NOT NULL CHECK (source IN ('typed', 'label', 'estimate')),
            confidence  REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
            PRIMARY KEY (plate, name)
        ) STRICT, WITHOUT ROWID;

        -- What was done to one meal's plate: `add` another plate on top (the
        -- target is a `meal_name` slug -- a sweet potato, a doughnut, a side
        -- of ranch) or `drop` one of the plate's own items (the target is the
        -- item's name). One tap each on the phone. Identity, like `preset`:
        -- the slug is not a foreign key, and the write path makes sure the
        -- add-on's name row exists.
        CREATE TABLE meal_mod (
            meal_id  INTEGER NOT NULL REFERENCES meal_log (id) ON DELETE CASCADE,
            kind     TEXT NOT NULL CHECK (kind IN ('add', 'drop')),
            target   TEXT NOT NULL CHECK (length(target) BETWEEN 1 AND 64),
            PRIMARY KEY (meal_id, kind, target)
        ) STRICT, WITHOUT ROWID;

        -- Modifiers offered on a plate before they were ever used -- the ones
        -- he listed once. `given` is their grace, as `meal_name.given` is a
        -- name's: thirty kept days unused and the chip goes, one use brings it
        -- back. Modifiers he makes on the phone need no row here; they are
        -- learned off `meal_mod`.
        CREATE TABLE plate_mod (
            plate   TEXT NOT NULL REFERENCES meal_name (slug)
                        ON DELETE CASCADE ON UPDATE CASCADE,
            kind    TEXT NOT NULL CHECK (kind IN ('add', 'drop')),
            target  TEXT NOT NULL CHECK (length(target) BETWEEN 1 AND 64),
            given   TEXT NOT NULL CHECK (given IS strftime('%Y-%m-%d', given)),
            PRIMARY KEY (plate, kind, target)
        ) STRICT, WITHOUT ROWID;
        """,
    ),
    (
        44,
        """
        -- A photo of an off-routine meal, waiting for its numbers. Asked for
        -- 2026-11-18: the meal is logged the moment the photo is taken (time +
        -- photo), and the numbers come later from a scheduled local Claude task
        -- that reads the photo a few times a day -- his choice, free and
        -- delayed, over a paid call per photo.
        --
        -- The picture itself is a file in `[paths].photos`, never a BLOB: the
        -- database says which meal it belongs to, the folder holds it.
        -- `state` is `waiting` until the batch has turned it into a plate (the
        -- meal then names that plate, and its size and quality are the
        -- estimate's), and `failed` for a photo that never decoded -- the meal
        -- is kept either way, because a write is never refused over a picture.
        CREATE TABLE meal_photo (
            meal_id  INTEGER PRIMARY KEY REFERENCES meal_log (id) ON DELETE CASCADE,
            file     TEXT UNIQUE CHECK (file IS NULL OR length(file) BETWEEN 5 AND 80),
            taken    TEXT NOT NULL,
            state    TEXT NOT NULL CHECK (state IN ('waiting', 'estimated', 'failed')),
            CHECK ((state = 'failed') = (file IS NULL))
        ) STRICT;

        CREATE INDEX meal_photo_state ON meal_photo (state);
        """,
    ),
    (
        45,
        """
        -- Boxing: the rounds, and a card for each spar. Asked for 2026-11-18,
        -- the week the pit opened. See `dashboard/rounds.py`.
        --
        -- 1. A round, as done: one row per round. A child of the session it
        --    was part of -- a round is a block inside a session, as a lift is,
        --    and the session carries the RPE and minutes the load model reads.
        --    He does not wear the watch boxing, so the phone's round clock is
        --    the only thing that can time this work; `source` says whether the
        --    seconds were clocked or typed in afterwards.
        --
        --    `mode` is CHECKed: these seven are counted per week the way sets
        --    are counted per muscle group, so they are composition in
        --    migration 33's sense. A new mode is a rebuild, which is the price
        --    of the count being trustworthy. `card` is the opposite case -- an
        --    id from `rounds.toml`, a file that is edited while the rows are
        --    not -- so it is checked for shape at the boundary and nothing
        --    here.
        --
        --    `seconds` is what ran: a paused round counts the time it was
        --    running, and a round ended early counts what it got to. `planned`
        --    is the length the clock was set to, so "ended a 2:00 round at
        --    1:10" stays readable afterwards.
        CREATE TABLE round_log (
            id          INTEGER PRIMARY KEY,
            session_id  INTEGER NOT NULL REFERENCES training_session (id) ON DELETE CASCADE,
            n           INTEGER NOT NULL CHECK (n BETWEEN 1 AND 99),
            mode        TEXT NOT NULL CHECK (mode IN (
                            'shadow', 'bag', 'mitts', 'speed_bag', 'slip_bag',
                            'rope', 'spar')),
            seconds     INTEGER NOT NULL CHECK (seconds BETWEEN 1 AND 900),
            planned     INTEGER CHECK (planned IS NULL OR planned BETWEEN 10 AND 900),
            started     TEXT CHECK (started IS NULL OR (started IS strftime('%H:%M', started)
                                                       AND started < '24:00')),
            card        TEXT CHECK (card IS NULL OR length(card) BETWEEN 2 AND 32),
            source      TEXT NOT NULL CHECK (source IN ('clock', 'typed')),
            UNIQUE (session_id, n)
        ) STRICT;

        CREATE INDEX round_log_session ON round_log (session_id);

        -- 2. One spar, against one partner. He changed the card on the day:
        --    who it was and how strong, and his own offense, defense and
        --    cardio, 1-5 with 5 good. `strength` is the partner's, against
        --    him: 1 much weaker, 3 even, 5 much stronger -- the one scale here
        --    where the middle is the ordinary answer.
        --
        --    `head` is a rough count of hard shots taken to the head, in
        --    buckets because a rough count is all anyone can give an hour
        --    later, and a bucket says how rough it is. It is the number that
        --    matters most after last year's concussion protocol.
        --
        --    `film` is a link, added at the time or later -- someone else
        --    films and sends it on. Several spars per session are allowed: a
        --    session is an evening, a spar is a partner.
        CREATE TABLE spar_log (
            id          INTEGER PRIMARY KEY,
            session_id  INTEGER NOT NULL REFERENCES training_session (id) ON DELETE CASCADE,
            opponent    TEXT CHECK (opponent IS NULL OR length(opponent) BETWEEN 1 AND 40),
            strength    INTEGER NOT NULL CHECK (strength BETWEEN 1 AND 5),
            rounds      INTEGER NOT NULL CHECK (rounds BETWEEN 1 AND 20),
            round_s     INTEGER NOT NULL CHECK (round_s BETWEEN 30 AND 600),
            rounds_source TEXT NOT NULL CHECK (rounds_source IN ('clock', 'typed')),
            offense     INTEGER NOT NULL CHECK (offense BETWEEN 1 AND 5),
            defense     INTEGER NOT NULL CHECK (defense BETWEEN 1 AND 5),
            cardio      INTEGER NOT NULL CHECK (cardio BETWEEN 1 AND 5),
            head        TEXT NOT NULL CHECK (head IN ('0', '1-2', '3-5', '6-10', '11+')),
            film        TEXT CHECK (film IS NULL OR (length(film) BETWEEN 10 AND 500
                                                     AND film LIKE 'http%')),
            note        TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 200)
        ) STRICT;

        CREATE INDEX spar_log_session ON spar_log (session_id);

        -- 3. `neck` joins the feel log's symptoms, so the morning after a spar
        --    can ask about it beside `headache`. A CHECK cannot be widened in
        --    place, so the table is rebuilt; nothing references it, and its
        --    rows are copied across unchanged.
        ALTER TABLE feel_tag RENAME TO feel_tag_old;

        CREATE TABLE feel_tag (
            feel_id   INTEGER NOT NULL REFERENCES feel_log (id) ON DELETE CASCADE,
            tag       TEXT NOT NULL CHECK (tag IN (
                          'sleepy', 'drained', 'malaise', 'flat',
                          'down', 'on_edge', 'irritable',
                          'sore_throat', 'stuffy', 'cough', 'feverish', 'achy',
                          'headache', 'shaky', 'dizzy', 'hungry', 'thirsty',
                          'nauseous', 'gut', 'sore', 'hurt', 'neck', 'foggy')),
            severity  INTEGER CHECK (severity IS NULL OR severity BETWEEN 1 AND 3),
            CHECK ((severity IS NULL) = (tag IN (
                'sleepy', 'drained', 'malaise', 'flat', 'down', 'on_edge', 'irritable'))),
            PRIMARY KEY (feel_id, tag)
        ) STRICT;

        INSERT INTO feel_tag (feel_id, tag, severity)
            SELECT feel_id, tag, severity FROM feel_tag_old;

        DROP TABLE feel_tag_old;
        """,
    ),
    (
        46,
        """
        -- Naps, timed on the watch. Asked for 2026-11-24.
        --
        -- The watch's own nap detection misses naps, and a home-screen web app
        -- on an iPhone cannot ring once the screen locks, so the nap is a
        -- Connect IQ app on his Forerunner: he picks a length, it buzzes him
        -- awake, and it asks two questions on the wrist. This table is only
        -- where that lands (POST /api/watch/nap).
        --
        -- `date`, `hour` and `minute` are when he lay down, like every other
        -- quick log's are when the thing happened. `minutes` is down to up --
        -- start to the button that stopped the alarm, or to "up early" -- and
        -- `planned` is the length he picked, so a 30 that ran 41 (he lay there)
        -- or 12 (he gave up) stays readable. Neither is time asleep. Nobody
        -- knows that, and `sleep` is the honest version of it.
        --
        -- `sleep` and `after` are composition in migration 33's sense -- a
        -- closed set that gets counted -- so CHECKed. `after` is nullable: on
        -- waking the answer is groggy for everyone, so it is skippable rather
        -- than a row that teaches you to press it.
        --
        -- The start minute is UNIQUE because the watch retries until it reads
        -- the row back, over a Bluetooth relay that can drop the answer after
        -- the write landed. A resend is the same nap, never a second one.
        --
        -- Read by the next morning's recovery zoom, as a line and never a
        -- score: a nap is usually a bad night being paid back, so adding it
        -- would make that night look fine, and most days have none, which must
        -- not read as a missing input.
        CREATE TABLE nap_log (
            id       INTEGER PRIMARY KEY,
            date     TEXT NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            hour     INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            minute   INTEGER NOT NULL CHECK (minute BETWEEN 0 AND 59),
            minutes  INTEGER NOT NULL CHECK (minutes BETWEEN 5 AND 240),
            planned  INTEGER CHECK (planned IS NULL OR planned BETWEEN 5 AND 240),
            sleep    TEXT NOT NULL CHECK (sleep IN ('asleep', 'dozed', 'awake')),
            after    TEXT CHECK (after IS NULL OR after IN ('groggy', 'same', 'fresher')),
            UNIQUE (date, hour, minute)
        ) STRICT;
        """,
    ),
    (
        47,
        """
        -- Yesterday's meals, answered the next morning. Asked for 2026-11-25
        -- ("C, then B" on the diet logging page): a usual meal was already two
        -- taps, and what blanked the energy balance was whole days with nothing
        -- logged. The check-in now asks about each meal slot yesterday left
        -- empty -- the slots are `[[feel.meals]]`, by name -- and this is where
        -- the answer lands.
        --
        -- `ate` names the meal it became (the guessed plate, at the usual hour,
        -- with its learned fills), `skipped` says he did not eat, `unknown`
        -- says he cannot remember. The last two are the point of the table:
        -- before it, a skipped dinner and a forgotten one were the same hole.
        -- A day with an `unknown` slot is known to be incomplete, so its intake
        -- is left out of the energy balance; a `skipped` slot counts as
        -- answered.
        --
        -- One row per slot: answering again replaces the answer (a resend out
        -- of the phone's queue is the same answer, never a second meal).
        -- Deleting the meal from the list deletes the answer with it, so the
        -- slot is asked again rather than left saying `ate` with no meal.
        CREATE TABLE meal_gap (
            date     TEXT NOT NULL CHECK (date IS strftime('%Y-%m-%d', date)),
            slot     TEXT NOT NULL CHECK (length(slot) BETWEEN 1 AND 16),
            answer   TEXT NOT NULL CHECK (answer IN ('ate', 'skipped', 'unknown')),
            meal_id  INTEGER UNIQUE REFERENCES meal_log (id) ON DELETE CASCADE,
            CHECK ((answer = 'ate') = (meal_id IS NOT NULL)),
            PRIMARY KEY (date, slot)
        ) STRICT;
        """,
    ),
    (
        48,
        """
        -- Meals from words, and the questions about a photo. Asked for
        -- 2026-11-27, after the eat-tab mock: a photo was the easiest way in
        -- and describing a plate in words beat searching for it, but a photo
        -- alone cannot say whether the salad had oil on it.
        --
        -- `meal_photo` is rebuilt so a meal can be words alone: `file` NULL
        -- and `waiting` is a described meal (its words are `meal_log.note`),
        -- and `failed` still means a picture that never decoded. `rough` is
        -- a big shared meal -- Thanksgiving, a buffet at the bouts -- logged
        -- as a photo or a line and how much of it he ate, counted toward the
        -- energy balance and marked as rough wherever it is shown.
        --
        -- `meal_ask` is one meal's conversation with the laptop's Claude Code
        -- (`dashboard/ask.py`): `thinking` while it runs, `asked` while its
        -- questions wait for him, `done` once an estimate was applied, and
        -- `failed` when it could not run -- that meal then waits for the
        -- scheduled photo batch exactly as before. `draft` is the first
        -- round's estimate, applied as it stands when he skips the questions
        -- or never answers them. The three JSON columns are read only by
        -- `ask.py`, through pydantic models.
        CREATE TABLE meal_photo_new (
            meal_id  INTEGER PRIMARY KEY REFERENCES meal_log (id) ON DELETE CASCADE,
            file     TEXT UNIQUE CHECK (file IS NULL OR length(file) BETWEEN 5 AND 80),
            taken    TEXT NOT NULL,
            state    TEXT NOT NULL CHECK (state IN ('waiting', 'estimated', 'failed')),
            rough    INTEGER NOT NULL DEFAULT 0 CHECK (rough IN (0, 1)),
            CHECK (state <> 'failed' OR file IS NULL)
        ) STRICT;
        INSERT INTO meal_photo_new (meal_id, file, taken, state)
            SELECT meal_id, file, taken, state FROM meal_photo;
        DROP TABLE meal_photo;
        ALTER TABLE meal_photo_new RENAME TO meal_photo;
        CREATE INDEX meal_photo_state ON meal_photo (state);

        CREATE TABLE meal_ask (
            meal_id    INTEGER PRIMARY KEY REFERENCES meal_log (id) ON DELETE CASCADE,
            state      TEXT NOT NULL CHECK (state IN ('thinking', 'asked', 'done', 'failed')),
            round      INTEGER NOT NULL DEFAULT 1 CHECK (round IN (1, 2)),
            questions  TEXT CHECK (questions IS NULL OR json_valid(questions)),
            answers    TEXT CHECK (answers IS NULL OR json_valid(answers)),
            draft      TEXT CHECK (draft IS NULL OR json_valid(draft)),
            said       TEXT CHECK (said IS NULL OR length(said) <= 200),
            updated    TEXT NOT NULL
        ) STRICT;
        """,
    ),
    (
        49,
        """
        -- Test day: the weekly battery that fills the Capacity hex. Asked for
        -- 2026-11-18 (prompt 6 of the athlete profile). What each test *is* --
        -- its unit, which stat it feeds, which way is better -- lives in the
        -- tracked testday.toml; these two tables are only what was measured.
        --
        -- `test_day` is the conditions, once per day: hours slept the night
        -- before and hours since eating, because a heart check two hours after
        -- lunch and one forty minutes after it are different tests. Both are
        -- nullable: a result entered without them is still a result.
        --
        -- `test_result` is one number. `part` is the side (`left`, `right`),
        -- the body region for a re-rate (`ankle_right`), or '' for a test with
        -- neither. `test` is not CHECKed against a list, because the list is
        -- the file and grows without a migration; the server refuses an id the
        -- file does not know. `unit` is stored with every row so that a test
        -- whose unit is changed in the file is not compared across the change.
        --
        -- One row per (date, test, part): entering it again replaces it. The
        -- phone posts each test as it is done, from a queue that can resend,
        -- and a resend must be the same result, never a second one.
        CREATE TABLE test_day (
            date     TEXT PRIMARY KEY CHECK (date IS strftime('%Y-%m-%d', date)),
            sleep_h  REAL CHECK (sleep_h IS NULL OR sleep_h BETWEEN 0 AND 16),
            fed_h    REAL CHECK (fed_h IS NULL OR fed_h BETWEEN 0 AND 24),
            note     TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 280)
        ) STRICT;

        CREATE TABLE test_result (
            date   TEXT NOT NULL REFERENCES test_day (date) ON DELETE CASCADE,
            test   TEXT NOT NULL CHECK (test GLOB '[a-z]*' AND length(test) <= 32),
            part   TEXT NOT NULL DEFAULT '' CHECK (length(part) <= 32),
            value  REAL NOT NULL CHECK (value >= 0),
            unit   TEXT NOT NULL CHECK (length(unit) BETWEEN 1 AND 16),
            PRIMARY KEY (date, test, part)
        ) STRICT;
        """,
    ),
    (
        50,
        """
        -- The session logger as a boxer's notebook. Asked for 2026-11-27.
        --
        -- `watch_activity` gains what Garmin's activity list already carries
        -- and the sync was throwing away: distance and average speed (runs,
        -- bikes, treadmill), the primary-benefit label Garmin prints under
        -- training effect (`VO2MAX`, `TEMPO`, `SPEED`...), seconds in each of
        -- the five heart-rate zones, and -- for an activity with more than one
        -- lap -- the laps, from one extra call per activity. The FR165 does
        -- not compute an exercise-load number, which is why there is no
        -- column for one. `zones` is a JSON array of five numbers; `laps` a
        -- JSON array of objects, read only through `WatchLap`.
        ALTER TABLE watch_activity ADD COLUMN distance_m REAL
            CHECK (distance_m IS NULL OR distance_m BETWEEN 0 AND 500000);
        ALTER TABLE watch_activity ADD COLUMN speed REAL
            CHECK (speed IS NULL OR speed BETWEEN 0 AND 50);
        ALTER TABLE watch_activity ADD COLUMN benefit TEXT
            CHECK (benefit IS NULL OR length(benefit) BETWEEN 1 AND 32);
        ALTER TABLE watch_activity ADD COLUMN zones TEXT
            CHECK (zones IS NULL OR json_valid(zones));
        ALTER TABLE watch_activity ADD COLUMN laps TEXT
            CHECK (laps IS NULL OR json_valid(laps));

        -- What a fix-it card's rounds were spent on, typed before the clock
        -- started. On the session the rounds went up with.
        ALTER TABLE training_session ADD COLUMN fix TEXT
            CHECK (fix IS NULL OR length(fix) BETWEEN 1 AND 120);

        -- The post-practice notebook page: what he learned, what needs work,
        -- and whether he sparred. One per day -- saving again replaces it,
        -- which is also what makes a resend out of the phone's queue
        -- harmless. `session_id` is the practice HIIT the same form logged
        -- (the rest of practice is technique work and is not logged as
        -- load); the note outlives that session being deleted.
        CREATE TABLE practice_note (
            date        TEXT PRIMARY KEY CHECK (date IS strftime('%Y-%m-%d', date)),
            session_id  INTEGER UNIQUE REFERENCES training_session (id) ON DELETE SET NULL,
            learned     TEXT NOT NULL DEFAULT '' CHECK (length(learned) <= 500),
            work_on     TEXT NOT NULL DEFAULT '' CHECK (length(work_on) <= 500),
            sparred     INTEGER NOT NULL DEFAULT 0 CHECK (sparred IN (0, 1))
        ) STRICT;
        """,
    ),
    (
        51,
        """
        -- The goals board's progress. Asked for 2026-12-18 with the winter
        -- break redesign. What a goal *is* -- its target, its steps, its
        -- options -- is the hand-edited goals.toml; this is only what he did
        -- about it on the dash.
        --
        -- Append-only: one row per tick, typed number, chosen option or
        -- done-mark, and the latest row for a (season, goal, field) is the
        -- answer. Unticking is a row too, so the history of a goal is all
        -- here and nothing is ever updated in place.
        --
        -- `field` is `value` (a typed number), `choice` (a decision's
        -- option, '' for none), `done` ('1' / '0'), or `step:<text>` -- a
        -- step is keyed by its words, so reordering the file keeps every
        -- tick on its step, and rewording one starts it unticked. `season`
        -- is in the key so a goal id reused next season starts clean.
        -- Neither is CHECKed against the file: the file is the list, and it
        -- changes without a migration; the server refuses a goal or a step
        -- the file does not name.
        CREATE TABLE goal_progress (
            id       INTEGER PRIMARY KEY,
            season   TEXT NOT NULL CHECK (length(season) BETWEEN 1 AND 64),
            goal_id  TEXT NOT NULL CHECK (length(goal_id) BETWEEN 1 AND 64),
            field    TEXT NOT NULL CHECK (
                field IN ('value', 'choice', 'done')
                OR (field GLOB 'step:?*' AND length(field) <= 205)
            ),
            value    TEXT NOT NULL CHECK (length(value) <= 200),
            at       TEXT NOT NULL
        ) STRICT;
        CREATE INDEX goal_progress_key ON goal_progress (season, goal_id, field, id);
        """,
    ),
    (
        52,
        """
        -- A run's distance, typed over the watch's. Asked for 2026-12-19.
        --
        -- The FR165 guesses treadmill distance from wrist swing and guesses
        -- short: 23:31 on the treadmill on 2026-12-05 read 2.74 km. The
        -- treadmill's own console is the better number, so he types it here.
        -- A column of its own rather than an edit to `distance_m`, because
        -- the sync rewrites `distance_m` on every pull and would put the
        -- watch's guess straight back; the upsert never names this column,
        -- so a re-sync leaves it alone. NULL is "the watch's figure stands".
        -- Read only through `quotas.run_distance_m`.
        ALTER TABLE watch_activity ADD COLUMN distance_override_m REAL
            CHECK (distance_override_m IS NULL OR distance_override_m BETWEEN 0 AND 500000);
        """,
    ),
]

SCHEMA_VERSION = max(v for v, _ in MIGRATIONS)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every migration newer than the file's user_version.

    Each migration runs inside its own transaction together with the
    user_version bump, so a failure part-way leaves the version untouched and
    the migration is retried whole on the next start rather than half-applied.
    """
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    applied = 0
    for version, sql in sorted(MIGRATIONS):
        if version <= current:
            continue
        # BEGIN/COMMIT live inside the script rather than around it:
        # executescript issues an implicit COMMIT for any pending transaction
        # before it runs, so an outer BEGIN would be discarded and the DDL
        # would land unprotected. PRAGMA takes no bound parameter, but the
        # version is an int literal from this module, never user input.
        script = f"BEGIN;\n{sql}\nPRAGMA user_version = {int(version)};\nCOMMIT;"
        try:
            conn.executescript(script)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        applied += 1
    return applied
