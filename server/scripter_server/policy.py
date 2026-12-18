from .security import error

LEVELS = {"none": 0, "read": 1, "comment": 2, "edit": 3}
ROLES = {"owner": 3, "author": 3, "editor": 2, "reader": 1}


def membership(db, project, account, owner=False, manage=False):
    row = db.execute(
        """SELECT p.*, m.default_level, CASE WHEN p.owner=? THEN 'owner' ELSE m.role END AS role
           FROM projects p LEFT JOIN members m ON m.project=p.id AND m.account=?
           WHERE p.id=? AND p.recovery_locked=0 AND (p.owner=? OR m.account IS NOT NULL)""",
        (account, account, project, account),
    ).fetchone()
    if not row:
        error(404, "not_found")
    if owner and row["role"] != "owner":
        error(403, "owner_required")
    if row["lifecycle"] == "deleted" and not (manage and row["role"] == "owner"):
        error(404, "not_found")
    if db.writable and row["lifecycle"] != "active" and not manage:
        error(409, "project_read_only")
    return row


def readable_chapters(db, project, account, role):
    return {
        row["id"]: row for row in db.execute(
            """SELECT c.id,c.title,c.revision,c.comments_revision,c.position,
               min(?,coalesce(r.level,m.default_level,?)) AS level
               FROM chapters c LEFT JOIN chapter_rights r
               ON r.project=c.project AND r.chapter=c.id AND r.account=?
               LEFT JOIN members m ON m.project=c.project AND m.account=?
               WHERE c.project=? AND c.deleted=0 ORDER BY c.position,c.id""",
            (ROLES[role], ROLES[role], account, account, project),
        ) if row["level"] >= 1
    }


def chapter_access(db, project, identifier, account, level=1):
    project_row = membership(db, project, account)
    default = project_row['default_level']
    ceiling = ROLES[project_row['role']]
    row = db.execute(
        """SELECT c.*, min(?,coalesce(r.level,?)) AS level FROM chapters c
           LEFT JOIN chapter_rights r ON r.project=c.project AND r.chapter=c.id AND r.account=?
           WHERE c.project=? AND c.id=? AND c.deleted=0""",
        (ceiling, ceiling if default is None else default, account, project, identifier),
    ).fetchone()
    if row is None or row["level"] == 0:
        error(404, "not_found")
    if row["level"] < level:
        error(403, "chapter_permission")
    return row, project_row


def check_dependencies(db, project, identifiers):
    for identifier in set(identifiers):
        if not db.execute("SELECT 1 FROM chapters WHERE project=? AND id=? AND deleted=0", (project, identifier)).fetchone():
            error(400, "invalid_chapter_reference")
