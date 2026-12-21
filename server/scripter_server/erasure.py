from .documents import dump
from .security import DUMMY, digest


def erasure_plan(db, account):
    rows = db.execute(
        """SELECT p.id,p.title,s.account AS successor,a.name AS successor_name,
                  a.verified AND NOT a.disabled AND NOT a.recovery_locked AS eligible
           FROM projects p LEFT JOIN project_successors s ON s.project=p.id
           LEFT JOIN accounts a ON a.id=s.account
           WHERE p.owner=? ORDER BY p.id""",
        (account,),
    )
    projects = [dict(row) for row in rows]
    return {"projects": projects, "confirmation": digest(dump([account, projects]))}


def erase_account(db, account, outcomes):
    db.execute("PRAGMA secure_delete=ON")
    db.execute("INSERT OR IGNORE INTO account_erasures(account) VALUES(?)", (account,))
    db.executemany("INSERT OR IGNORE INTO erased_account_projects VALUES(?,?,?)",
                   ((account, project, successor) for project, successor in outcomes))
    for project, successor in outcomes:
        if successor:
            updated = db.execute(
                """UPDATE projects SET owner=?,settings_revision=settings_revision+1
                   WHERE id=? AND owner=?""", (successor, project, account),
            ).rowcount
            if updated:
                # The new owner must explicitly decide whether to issue further invitations.
                db.execute("DELETE FROM invites WHERE project=?", (project,))
                db.execute("DELETE FROM members WHERE project=? AND account=?", (project, successor))
                db.execute("DELETE FROM removed_members WHERE project=? AND account=?", (project, successor))
        else:
            db.execute("DELETE FROM projects WHERE id=? AND owner=?", (project, account))

    row = db.execute("SELECT email FROM accounts WHERE id=?", (account,)).fetchone()
    if row:
        db.execute("DELETE FROM invites WHERE email=?", (row[0],))
        db.execute("DELETE FROM registration_pending WHERE email=? OR account=?", (row[0], account))
    for table in ("sessions", "account_tokens", "presence", "members", "removed_members", "imports", "mutations", "conflicts"):
        db.execute(f"DELETE FROM {table} WHERE account=?", (account,))
    # Keep the manuscript history and reply structure of surviving projects.
    db.execute(
        """UPDATE comments SET author_name='Gelöschtes Konto',payload='{}',deleted=1,revision=revision+1
           WHERE author=? AND (deleted=0 OR payload<>'{}' OR author_name<>'Gelöschtes Konto')""", (account,),
    )
    db.execute(
        """UPDATE chapters SET comments_revision=comments_revision+1
           WHERE EXISTS (SELECT 1 FROM comments c WHERE c.project=chapters.project AND c.chapter=chapters.id AND c.author=?)""",
        (account,),
    )
    # An anonymous, unusable record keeps historical revision foreign keys intact.
    db.execute(
        """UPDATE accounts SET email=?,name='Gelöschtes Konto',password=?,verified=0,
           disabled=1,recovery_locked=1,epoch=epoch+1 WHERE id=?""",
        (account + "@deleted.invalid", DUMMY, account),
    )
