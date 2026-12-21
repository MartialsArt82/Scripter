CREATE TABLE project_successors (
    project TEXT PRIMARY KEY NOT NULL,
    account TEXT NOT NULL,
    FOREIGN KEY (project,account) REFERENCES members(project,account) ON DELETE CASCADE
);
CREATE TABLE account_erasures (
    sequence INTEGER PRIMARY KEY,
    account TEXT NOT NULL UNIQUE
);
CREATE TABLE erased_account_projects (
    account TEXT NOT NULL REFERENCES account_erasures(account) ON DELETE CASCADE,
    project TEXT NOT NULL,
    successor TEXT,
    PRIMARY KEY (account,project)
);
