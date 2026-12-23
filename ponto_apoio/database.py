"""Conexão, estrutura e atualizações do banco de dados SQLite."""

import sqlite3
from flask import g
from ponto_apoio.data_location import data_directory


SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    first_name TEXT NOT NULL,
    phone TEXT,
    email TEXT,
    program TEXT NOT NULL DEFAULT 'BYU MLP',
    notes TEXT,
    student_group TEXT NOT NULL DEFAULT '' CHECK(student_group IN ('', 'pc', 'cd')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_at TEXT,
    merged_into INTEGER REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    message_template TEXT NOT NULL,
    audience TEXT NOT NULL DEFAULT 'all' CHECK(audience IN ('all', 'pc', 'cd')),
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'closed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_at TEXT
);
CREATE TABLE IF NOT EXISTS sends (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'opened', 'sent', 'skip')),
    opened_at TEXT,
    sent_at TEXT,
    message_preview_at_send TEXT,
    UNIQUE(campaign_id, student_id),
    FOREIGN KEY(campaign_id) REFERENCES campaigns(id),
    FOREIGN KEY(student_id) REFERENCES students(id)
);
CREATE TABLE IF NOT EXISTS weekly_goals (
    week_start TEXT NOT NULL,
    day INTEGER NOT NULL CHECK(day BETWEEN 0 AND 3),
    target INTEGER NOT NULL CHECK(target >= 0),
    completed INTEGER NOT NULL DEFAULT 0 CHECK(completed >= 0),
    PRIMARY KEY (week_start, day)
);
CREATE TABLE IF NOT EXISTS pending_imports (
    token TEXT PRIMARY KEY,
    rows_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS import_reports (
    token TEXT PRIMARY KEY,
    added INTEGER NOT NULL,
    skipped INTEGER NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS weekly_outreach (
    week_start TEXT NOT NULL,
    student_id INTEGER NOT NULL REFERENCES students(id),
    outreach_type TEXT CHECK(outreach_type IN ('weekly', 'ra', 'personalized')),
    response_status TEXT CHECK(response_status IN ('unanswered', 'thanks', 'moderate', 'impactful')),
    follow_up_day INTEGER CHECK(follow_up_day BETWEEN 0 AND 4),
    doc_initial INTEGER NOT NULL DEFAULT 0 CHECK(doc_initial IN (0, 1)),
    doc_significant INTEGER NOT NULL DEFAULT 0 CHECK(doc_significant IN (0, 1)),
    doc_final INTEGER NOT NULL DEFAULT 0 CHECK(doc_final IN (0, 1)),
    PRIMARY KEY (week_start, student_id)
);
CREATE TABLE IF NOT EXISTS weekly_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    day INTEGER NOT NULL CHECK(day BETWEEN 0 AND 3),
    student_id INTEGER NOT NULL REFERENCES students(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(week_start, day, student_id),
    FOREIGN KEY(week_start, day) REFERENCES weekly_goals(week_start, day)
);
CREATE TABLE IF NOT EXISTS student_drops (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id),
    week_start TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS student_drops_by_student ON student_drops(student_id, week_start);
CREATE TABLE IF NOT EXISTS student_merges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES students(id),
    target_id INTEGER NOT NULL REFERENCES students(id),
    snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def database_path():
    """Retorna o local persistente do banco de dados do projeto."""
    return data_directory() / "outreaches.db"


def get_db():
    """Retorna a conexão SQLite da requisição atual."""
    if "db" not in g:
        path = database_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(path)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None):
    """Fecha a conexão SQLite ao final da requisição."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Cria as tabelas e aplica atualizações compatíveis ao banco existente."""
    db = get_db()
    db.executescript(SCHEMA)
    student_columns = {row[1] for row in db.execute("PRAGMA table_info(students)")}
    if "merged_into" not in student_columns:
        db.execute("ALTER TABLE students ADD COLUMN merged_into INTEGER REFERENCES students(id)")
    if "student_group" not in student_columns:
        db.execute("ALTER TABLE students ADD COLUMN student_group TEXT NOT NULL DEFAULT '' CHECK(student_group IN ('', 'pc', 'cd'))")
    if "program" in student_columns:
        db.execute("UPDATE students SET program='BYU MLP' WHERE program='BIU MLP'")
    columns = {row[1] for row in db.execute("PRAGMA table_info(campaigns)")}
    if "status" not in columns:
        db.execute("ALTER TABLE campaigns ADD COLUMN status TEXT NOT NULL DEFAULT 'open'")
    if "audience" not in columns:
        db.execute("ALTER TABLE campaigns ADD COLUMN audience TEXT NOT NULL DEFAULT 'all' CHECK(audience IN ('all', 'pc', 'cd'))")
    send_columns = {row[1] for row in db.execute("PRAGMA table_info(sends)")}
    if "message_preview_at_send" not in send_columns:
        db.execute("ALTER TABLE sends ADD COLUMN message_preview_at_send TEXT")
        # Use the preview available in the old database for earlier sends.
        db.execute("""
            UPDATE sends
            SET message_preview_at_send = (
                SELECT REPLACE(c.message_template, '{nome}', s.first_name)
                FROM campaigns c, students s
                WHERE c.id = sends.campaign_id AND s.id = sends.student_id
            )
            WHERE sent_at IS NOT NULL
        """)
    weekly_columns = {row[1] for row in db.execute("PRAGMA table_info(weekly_outreach)")}
    if "follow_up_day" not in weekly_columns:
        db.execute("ALTER TABLE weekly_outreach ADD COLUMN follow_up_day INTEGER CHECK(follow_up_day BETWEEN 0 AND 4)")
    for column in ("doc_initial", "doc_significant", "doc_final"):
        if column not in weekly_columns:
            db.execute(f"ALTER TABLE weekly_outreach ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0 CHECK({column} IN (0, 1))")
    db.commit()


def init_app(app):
    """Registra a manutenção do banco na aplicação Flask."""
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()
