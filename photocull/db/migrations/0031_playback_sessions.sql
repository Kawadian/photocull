ALTER TABLE derivative_files ADD COLUMN transient INTEGER NOT NULL DEFAULT 0
    CHECK (transient IN (0, 1));

CREATE TABLE playback_sessions (
    id TEXT PRIMARY KEY,
    generation INTEGER NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    updated_at REAL NOT NULL
) WITHOUT ROWID;

CREATE TABLE playback_leases (
    session_id TEXT NOT NULL REFERENCES playback_sessions(id) ON DELETE CASCADE,
    waiter TEXT NOT NULL,
    asset_id INTEGER NOT NULL,
    variant TEXT NOT NULL,
    version TEXT NOT NULL,
    urgent INTEGER NOT NULL CHECK (urgent IN (0, 1)),
    expires_at REAL NOT NULL,
    PRIMARY KEY (session_id, waiter),
    FOREIGN KEY (asset_id, variant, version)
        REFERENCES derivative_files(asset_id, variant, version) ON DELETE CASCADE
) WITHOUT ROWID;

CREATE INDEX playback_lease_file ON playback_leases(asset_id, variant, version, expires_at);
