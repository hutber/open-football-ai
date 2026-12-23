CREATE TABLE IF NOT EXISTS folder_progress (
    library_root text NOT NULL,
    folder_path text NOT NULL CHECK (folder_path <> ''),
    status text NOT NULL CHECK (status IN ('started', 'finished')),
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (library_root, folder_path)
);

-- A recording key identifies the source, including its size and modification time.
-- Two players can share both the shirt number and the team.
CREATE TABLE IF NOT EXISTS player_processing (
    game_key text NOT NULL,
    player_id text NOT NULL,
    source_path text NOT NULL,
    player_name text NOT NULL,
    shirt text NOT NULL,
    kit text,
    highlights boolean NOT NULL,
    stats boolean NOT NULL,
    processed_at timestamptz,
    PRIMARY KEY (game_key, player_id)
);

CREATE TABLE IF NOT EXISTS player_events (
    game_key text NOT NULL,
    player_id text NOT NULL,
    time_us bigint NOT NULL CHECK (time_us >= 0),
    active boolean NOT NULL DEFAULT true,
    evidence jsonb NOT NULL,
    verdict text NOT NULL DEFAULT 'pending' CHECK (verdict IN ('pending', 'confirmed', 'excluded')),
    action text NOT NULL DEFAULT 'touch' CHECK (action IN
        ('touch', 'pass_complete', 'pass_missed', 'assist', 'shot', 'goal', 'tackle', 'interception', 'recovery')),
    body_part text NOT NULL DEFAULT 'unknown' CHECK (body_part IN ('unknown', 'left', 'right', 'head', 'other')),
    duel text NOT NULL DEFAULT 'unknown' CHECK (duel IN ('unknown', 'won', 'lost')),
    possession_lost boolean NOT NULL DEFAULT false,
    pitch_x real CHECK (pitch_x BETWEEN 0 AND 1),
    pitch_y real CHECK (pitch_y BETWEEN 0 AND 1),
    CHECK ((pitch_x IS NULL) = (pitch_y IS NULL)),
    revision integer NOT NULL DEFAULT 0,
    PRIMARY KEY (game_key, player_id, time_us),
    FOREIGN KEY (game_key, player_id) REFERENCES player_processing (game_key, player_id)
);

ALTER TABLE player_processing ADD COLUMN IF NOT EXISTS clips jsonb;
ALTER TABLE player_processing ADD COLUMN IF NOT EXISTS match_totals jsonb;

-- Automatic estimates carry their own confidence. A confirmed or edited event keeps its
-- reviewed values when the match is processed again (revision > 0).
ALTER TABLE player_events ADD COLUMN IF NOT EXISTS confidence real CHECK (confidence BETWEEN 0 AND 1);
ALTER TABLE player_events ADD COLUMN IF NOT EXISTS identity real CHECK (identity BETWEEN 0 AND 1);
ALTER TABLE player_events ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'player';
ALTER TABLE player_processing ADD COLUMN IF NOT EXISTS tracking jsonb;

-- One shared scan per recording: every involvement on the ball, named or not.
CREATE TABLE IF NOT EXISTS match_analysis (
    game_key text PRIMARY KEY,
    source_path text NOT NULL,
    version integer NOT NULL,
    signature text NOT NULL,
    summary jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS match_events (
    game_key text NOT NULL REFERENCES match_analysis (game_key) ON DELETE CASCADE,
    time_us bigint NOT NULL CHECK (time_us >= 0),
    track integer NOT NULL,
    kit text,
    player_id text,
    action text NOT NULL,
    duel text NOT NULL,
    possession_lost boolean NOT NULL,
    confidence real NOT NULL,
    in_play boolean NOT NULL,
    evidence jsonb NOT NULL,
    PRIMARY KEY (game_key, time_us, track)
);

-- Who scored each goal moment and who set it up, as a person named them. The moment is matched
-- by time, so the names stay when the match is processed again.
CREATE TABLE IF NOT EXISTS match_goals (
    game_key text NOT NULL,
    time_us bigint NOT NULL CHECK (time_us >= 0),
    scorer text NOT NULL DEFAULT '',
    assist text NOT NULL DEFAULT '',
    scorer_time_us bigint,
    assist_time_us bigint,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (game_key, time_us)
);
