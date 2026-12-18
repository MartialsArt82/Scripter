CREATE TABLE server_identity (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    id TEXT NOT NULL,
    generation TEXT NOT NULL,
    restored_at INTEGER
);
INSERT INTO server_identity(singleton,id,generation) VALUES (
    1,
    lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)),2) || '-8' || substr(hex(randomblob(2)),2) || '-' || hex(randomblob(6))),
    lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)),2) || '-8' || substr(hex(randomblob(2)),2) || '-' || hex(randomblob(6)))
);

ALTER TABLE accounts ADD COLUMN recovery_locked INTEGER NOT NULL DEFAULT 0 CHECK (recovery_locked IN (0,1));
ALTER TABLE projects ADD COLUMN recovery_locked INTEGER NOT NULL DEFAULT 0 CHECK (recovery_locked IN (0,1));
ALTER TABLE projects ADD COLUMN lifecycle TEXT NOT NULL DEFAULT 'active' CHECK (lifecycle IN ('active','archived','deleted'));
ALTER TABLE projects ADD COLUMN settings_revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE materials ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE materials ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0,1));

CREATE TABLE registration_pending (
    email TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    invite TEXT REFERENCES invites(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL,
    account TEXT REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX registration_invite ON registration_pending(invite,expires);
CREATE INDEX registration_expiry ON registration_pending(expires);

CREATE TABLE invite_chapters (
    invite TEXT NOT NULL REFERENCES invites(id) ON DELETE CASCADE,
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    level INTEGER NOT NULL CHECK (level BETWEEN 0 AND 3),
    PRIMARY KEY (invite,chapter),
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE
);
DELETE FROM account_tokens WHERE purpose='verify';
UPDATE invites SET default_level=0 WHERE project IS NOT NULL AND default_level IS NULL;
DELETE FROM rate;

CREATE INDEX rate_expiry ON rate(bucket);
CREATE TABLE material_history (
    project TEXT NOT NULL,
    material TEXT NOT NULL,
    revision INTEGER NOT NULL,
    filename TEXT,
    payload TEXT NOT NULL,
    content BLOB,
    PRIMARY KEY (project,material,revision),
    FOREIGN KEY (project,material) REFERENCES materials(project,id) ON DELETE CASCADE
);
