CREATE TABLE accounts (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0,
    epoch INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sessions (
    digest TEXT PRIMARY KEY,
    account TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE INDEX session_account ON sessions(account);
CREATE TABLE account_tokens (
    digest TEXT PRIMARY KEY,
    account TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('verify','reset')),
    expires INTEGER NOT NULL,
    UNIQUE (account,purpose)
);
CREATE TABLE rate (
    key TEXT PRIMARY KEY,
    bucket INTEGER NOT NULL,
    count INTEGER NOT NULL
);
CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL REFERENCES accounts(id),
    title TEXT NOT NULL,
    metadata TEXT NOT NULL,
    created INTEGER NOT NULL,
    board_revision INTEGER NOT NULL DEFAULT 0,
    order_revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE members (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    account TEXT NOT NULL REFERENCES accounts(id),
    role TEXT NOT NULL CHECK (role IN ('author','editor','reader')),
    default_level INTEGER CHECK (default_level BETWEEN 0 AND 3),
    PRIMARY KEY (project,account)
);
CREATE INDEX member_account ON members(account);
CREATE TABLE imports (
    account TEXT NOT NULL REFERENCES accounts(id),
    operation TEXT NOT NULL,
    digest TEXT NOT NULL,
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    PRIMARY KEY (account,operation)
);
CREATE TABLE chapters (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    position INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    comments_revision INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    payload TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (project,id)
);
CREATE TABLE chapter_rights (
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    account TEXT NOT NULL,
    level INTEGER NOT NULL CHECK (level BETWEEN 0 AND 3),
    PRIMARY KEY (project,chapter,account),
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE,
    FOREIGN KEY (project,account) REFERENCES members(project,account) ON DELETE CASCADE
);
CREATE TABLE revisions (
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    revision INTEGER NOT NULL,
    payload TEXT NOT NULL,
    author TEXT NOT NULL REFERENCES accounts(id),
    created INTEGER NOT NULL,
    PRIMARY KEY (project,chapter,revision),
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE
);
CREATE TABLE mutations (
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    account TEXT NOT NULL REFERENCES accounts(id),
    key TEXT NOT NULL,
    digest TEXT NOT NULL,
    status INTEGER NOT NULL,
    response TEXT NOT NULL,
    created INTEGER NOT NULL,
    PRIMARY KEY (project,chapter,account,key),
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE
);
CREATE TABLE conflicts (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    account TEXT NOT NULL REFERENCES accounts(id),
    base_revision INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created INTEGER NOT NULL,
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE
);
CREATE TABLE comments (
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    id TEXT NOT NULL,
    parent TEXT,
    author TEXT NOT NULL REFERENCES accounts(id),
    author_name TEXT NOT NULL,
    payload TEXT NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    deleted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (project,chapter,id),
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE,
    FOREIGN KEY (project,chapter,parent) REFERENCES comments(project,chapter,id) ON DELETE CASCADE
);
CREATE TABLE invites (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    project TEXT REFERENCES projects(id) ON DELETE CASCADE,
    email TEXT,
    role TEXT CHECK (role IN ('author','editor','reader')),
    expires INTEGER NOT NULL,
    uses_left INTEGER NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    registrations INTEGER NOT NULL DEFAULT 0,
    default_level INTEGER CHECK (default_level BETWEEN 0 AND 3)
);
CREATE INDEX invite_project ON invites(project);
CREATE TABLE removed_members (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    account TEXT NOT NULL REFERENCES accounts(id),
    PRIMARY KEY (project,account)
);
CREATE TABLE notes (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (project,id)
);
CREATE TABLE note_links (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (project,id),
    FOREIGN KEY (project,source) REFERENCES notes(project,id) ON DELETE CASCADE,
    FOREIGN KEY (project,target) REFERENCES notes(project,id) ON DELETE CASCADE
);
CREATE TABLE materials (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    filename TEXT,
    payload TEXT NOT NULL,
    content BLOB,
    PRIMARY KEY (project,id),
    UNIQUE (project,filename)
);
CREATE TABLE material_chapters (
    project TEXT NOT NULL,
    material TEXT NOT NULL,
    chapter TEXT NOT NULL,
    PRIMARY KEY (project,material,chapter),
    FOREIGN KEY (project,material) REFERENCES materials(project,id) ON DELETE CASCADE,
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id)
);
CREATE TABLE presence (
    project TEXT NOT NULL,
    chapter TEXT NOT NULL,
    account TEXT NOT NULL REFERENCES accounts(id),
    expires INTEGER NOT NULL,
    PRIMARY KEY (project,chapter,account),
    FOREIGN KEY (project,chapter) REFERENCES chapters(project,id) ON DELETE CASCADE
);
