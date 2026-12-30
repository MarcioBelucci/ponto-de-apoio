"""Piloto compartilhado com base fictícia separada do aplicativo portátil."""

from contextlib import closing
from datetime import timedelta
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlparse

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

from ponto_apoio.pagination import paginate
from ponto_apoio.pilot_auth import AuthUnavailable, SupabaseEmailAuth
from ponto_apoio.pilot_board import SCHEMA as BOARD_SCHEMA, register_pilot_board
from ponto_apoio.pilot_campaigns import SCHEMA as CAMPAIGN_SCHEMA
from ponto_apoio.pilot_campaigns import (
    SEND_STATUSES, STUDENT_GROUPS, assignment_campaign_history, attach_to_open_campaigns,
    list_campaigns, register_pilot_campaigns, remove_pending_outside_audience, weekly_campaign_coverage,
)
from ponto_apoio.pilot_db import PilotDatabase, utc_timestamp
from ponto_apoio.pilot_drops import SCHEMA as DROPS_SCHEMA, migrate_drop_period, register_pilot_drops
from ponto_apoio.pilot_import import SCHEMA as IMPORT_SCHEMA, register_pilot_import
from ponto_apoio.pilot_students import (
    DUPLICATE_STUDENT_WARNING, active_mentor, active_mentors, assign_student, has_duplicate_active_student,
    insert_student, merge_candidates, register_pilot_students, student_profile,
)
from ponto_apoio.pilot_weekly import SCHEMA as WEEKLY_SCHEMA
from ponto_apoio.pilot_weekly import (
    FOLLOW_UP_TYPES, OUTREACH_TYPES, RESPONSE_STATUSES, assignment_history, current_week, register_pilot_weekly,
    weekly_return_url,
)
from ponto_apoio.services.students import normalize_search
from ponto_apoio.services.weekly_outreach import DOCUMENTATION_FIELDS


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('supervisor', 'mentor')),
    enabled INTEGER NOT NULL DEFAULT 1,
    auth_id TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS demo_students (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES demo_students(id),
    mentor_id INTEGER NOT NULL REFERENCES accounts(id),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at TEXT,
    demo_activity TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS active_assignment ON assignments(student_id) WHERE ended_at IS NULL;
"""

EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
PENDING_SECONDS = 600
STUDENT_PROFILE_COLUMNS = {
    "phone": "TEXT NOT NULL DEFAULT ''",
    "email": "TEXT NOT NULL DEFAULT ''",
    "program": "TEXT NOT NULL DEFAULT 'BYU MLP'",
    "notes": "TEXT NOT NULL DEFAULT ''",
    "merged_into": "INTEGER REFERENCES demo_students(id)",
    "country": "TEXT NOT NULL DEFAULT ''",
    "student_group": "TEXT NOT NULL DEFAULT '' CHECK(student_group IN ('', 'pc', 'cd'))",
    "group_needs_review": "INTEGER NOT NULL DEFAULT 0 CHECK(group_needs_review IN (0, 1))",
}


def create_pilot(config=None, email_auth=None):
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.from_mapping(
        SECRET_KEY=os.getenv("PILOT_SECRET_KEY"),
        PILOT_DATABASE_URL=os.getenv("PILOT_DATABASE_URL", "").strip(),
        PILOT_DATABASE=os.getenv("PILOT_DATABASE")
        or Path(__file__).resolve().parent.parent / "data" / "shared-pilot.sqlite3",
        PILOT_SUPERVISOR=os.getenv("PILOT_SUPERVISOR_EMAIL", ""),
        PILOT_MENTOR_ONE=os.getenv("PILOT_MENTOR_ONE_EMAIL", ""),
        PILOT_MENTOR_TWO=os.getenv("PILOT_MENTOR_TWO_EMAIL", ""),
        SESSION_COOKIE_NAME="ponto_pilot_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=4),
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    )
    app.config.update(config or {})
    if len(app.secret_key or "") < 32:
        raise ValueError("Defina PILOT_SECRET_KEY com pelo menos 32 caracteres aleatórios.")
    if email_auth is None:
        project_url = os.getenv("PILOT_SUPABASE_URL", "").strip()
        public_key = os.getenv("PILOT_SUPABASE_KEY", "").strip()
        parsed = urlparse(project_url)
        if parsed.scheme != "https" or not parsed.hostname or not public_key:
            raise ValueError("Defina PILOT_SUPABASE_URL (HTTPS) e PILOT_SUPABASE_KEY (chave publicável).")
        email_auth = SupabaseEmailAuth(project_url, public_key)

    if os.getenv("RENDER") == "true" and not app.testing and not app.config["PILOT_DATABASE_URL"]:
        raise ValueError("Defina PILOT_DATABASE_URL para usar o PostgreSQL no Render.")
    with closing(PilotDatabase.connect(app.config)) as db, db.transaction():
        db.create_tables(SCHEMA + WEEKLY_SCHEMA + DROPS_SCHEMA + BOARD_SCHEMA + IMPORT_SCHEMA + CAMPAIGN_SCHEMA)
        migrate_drop_period(db)
        columns = {column[0] for column in db.execute("SELECT * FROM demo_students LIMIT 0").description}
        for column, definition in STUDENT_PROFILE_COLUMNS.items():
            if column not in columns:
                db.execute(f"ALTER TABLE demo_students ADD COLUMN {column} {definition}")
        if "student_group" not in columns and {"is_pc", "is_cd"} <= columns:
            db.execute("""
                UPDATE demo_students
                SET student_group=CASE
                      WHEN is_pc=1 AND is_cd=0 THEN 'pc'
                      WHEN is_pc=0 AND is_cd=1 THEN 'cd'
                      ELSE ''
                    END,
                    group_needs_review=CASE WHEN is_pc=1 AND is_cd=1 THEN 1 ELSE 0 END
            """)
        campaign_columns = {column[0] for column in db.execute("SELECT * FROM pilot_campaigns LIMIT 0").description}
        if "archived_at" not in campaign_columns:
            db.execute("ALTER TABLE pilot_campaigns ADD COLUMN archived_at TEXT")
        if "audience" not in campaign_columns:
            db.execute("ALTER TABLE pilot_campaigns ADD COLUMN audience TEXT NOT NULL DEFAULT 'all' CHECK(audience IN ('all', 'pc', 'cd'))")
        db.execute("UPDATE demo_students SET program='BYU MLP' WHERE program='BIU MLP'")
        if not db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            seed_pilot(db, app.config)

    def get_db():
        if "pilot_db" not in g:
            g.pilot_db = PilotDatabase.connect(app.config)
        return g.pilot_db

    @app.teardown_appcontext
    def close_db(_error):
        db = g.pop("pilot_db", None)
        if db is not None:
            db.close()

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def check_access():
        if request.method == "POST":
            expected = session.get("_csrf", "")
            if not expected or not secrets.compare_digest(expected.encode(), request.form.get("_csrf", "").encode()):
                abort(400)

        if request.endpoint in ("login", "verify", "static", None):
            return None
        g.account = get_db().execute(
            "SELECT * FROM accounts WHERE id=? AND enabled=1", (session.get("account_id"),)
        ).fetchone()
        if g.account is None:
            session.clear()
            return redirect(url_for("login"))
        return None

    @app.after_request
    def prevent_cached_history(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/entrar", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("pilot/login.html", verifying=False)
        email = request.form.get("email", "").strip().casefold()
        account = get_db().execute(
            "SELECT id FROM accounts WHERE email=? AND enabled=1", (email,)
        ).fetchone()
        # Both eligible and ineligible addresses get the same response.
        session["pending_email"] = email if account else ""
        session["pending_at"] = int(time.time())
        if account:
            try:
                email_auth.send_code(email)
            except AuthUnavailable:
                app.logger.warning("O provedor não aceitou um pedido de código do piloto.")
        return redirect(url_for("verify"))

    @app.route("/confirmar", methods=["GET", "POST"])
    def verify():
        if not 0 <= time.time() - session.get("pending_at", 0) < PENDING_SECONDS:
            return redirect(url_for("login"))
        if request.method == "GET":
            return render_template("pilot/login.html", verifying=True)

        email = session.get("pending_email")
        code = request.form.get("code", "").strip()
        db = get_db()
        account = db.execute(
            "SELECT id FROM accounts WHERE email=? AND enabled=1", (email,)
        ).fetchone()
        if account and re.fullmatch(r"[0-9]{6,10}", code):
            try:
                auth_id = email_auth.verify_code(email, code)
            except AuthUnavailable:
                flash("Não foi possível validar o código agora. Tente novamente.", "error")
                return redirect(url_for("verify"))
            if auth_id:
                with db.transaction():
                    matched = db.execute(
                        """UPDATE accounts SET auth_id=? WHERE id=? AND enabled=1
                           AND (auth_id IS NULL OR auth_id=?)
                           AND NOT EXISTS (SELECT 1 FROM accounts WHERE auth_id=? AND id<>?)""",
                        (auth_id, account["id"], auth_id, auth_id, account["id"]),
                    ).rowcount
                if matched:
                    session.clear()
                    session["account_id"] = account["id"]
                    session.permanent = True
                    return redirect(url_for("pilot_weekly"))

        flash("Código inválido ou expirado. Confira o código ou solicite outro.", "error")
        return redirect(url_for("verify"))

    @app.post("/sair")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def pilot_home():
        # Preserve links to the portfolio created before it moved to /carteira.
        portfolio_filters = {name: request.args[name] for name in ("view", "q", "page") if name in request.args}
        if portfolio_filters:
            return redirect(url_for("portfolio", **portfolio_filters))
        return redirect(url_for("pilot_weekly"))

    @app.get("/carteira")
    def portfolio():
        db = get_db()
        supervisor = g.account["role"] == "supervisor"
        history = request.args.get("view") == "history"
        search = request.args.get("q", "").strip()
        terms = normalize_search(search).split()
        visible_students = db.execute("""
            SELECT s.id, s.name, s.country, s.student_group, s.group_needs_review
            FROM demo_students s JOIN assignments a ON s.id=a.student_id
            WHERE ? OR a.mentor_id=?
            GROUP BY s.id, s.name, s.country, s.student_group, s.group_needs_review
            HAVING MAX(CASE WHEN a.ended_at IS NULL THEN 1 ELSE 0 END)=?
            ORDER BY LOWER(s.name), s.name, s.id
        """, (supervisor, g.account["id"], 0 if history else 1)).fetchall()
        filtered = [
            student for student in visible_students
            if all(term in normalize_search(student["name"]) for term in terms)
        ]
        students, total, page, pages = paginate(filtered, request.args.get("page", type=int))
        mentors = db.execute(
            "SELECT id, name, email, enabled FROM accounts WHERE role='mentor' ORDER BY name"
        ).fetchall() if supervisor else []
        return render_template(
            "pilot/portfolio.html", students=students, mentors=mentors, supervisor=supervisor,
            history=history, search=search, total=total, page=page, pages=pages, student_groups=STUDENT_GROUPS,
        )

    @app.post('/carteira/grupos')
    def pilot_bulk_student_groups():
        if g.account['role'] != 'mentor':
            abort(403)
        group = request.form.get('student_group')
        if group == 'none':
            group = ''
        student_ids = set(request.form.getlist('student_ids', type=int))
        if group not in STUDENT_GROUPS or not student_ids or len(student_ids) > 100:
            abort(400)
        db = get_db()
        mentor_id = g.account['id']
        with db.transaction():
            assignments = db.execute('''
                SELECT a.id, a.student_id FROM assignments a
                JOIN demo_students s ON s.id=a.student_id AND s.merged_into IS NULL
                JOIN accounts m ON m.id=a.mentor_id AND m.enabled=1
                WHERE a.mentor_id=? AND a.ended_at IS NULL
            ''', (mentor_id,)).fetchall()
            selected = [row for row in assignments if row['student_id'] in student_ids]
            if len(selected) != len(student_ids):
                abort(404)
            for row in selected:
                db.execute('UPDATE demo_students SET student_group=?, group_needs_review=0 WHERE id=?',
                           (group, row['student_id']))
                remove_pending_outside_audience(db, assignment_id=row['id'])
                attach_to_open_campaigns(db, row['id'], mentor_id)
        flash(f'Grupo atualizado para {len(selected)} aluno(s).', 'success')
        return redirect(url_for('portfolio', q=request.form.get('q') or None,
                                page=request.form.get('page', type=int)))

    @app.post("/alunos")
    def register_student():
        if g.account["role"] != "supervisor":
            abort(403)

        mentor = request.form.get("mentor", type=int)
        try:
            profile = student_profile(request.form)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("portfolio"))

        db = get_db()
        with db.transaction():
            if not active_mentor(db, mentor):
                flash("Selecione um mentor ativo para cadastrar o aluno.", "error")
                return redirect(url_for("portfolio"))
            student_id = insert_student(db, profile, mentor)
            duplicate = has_duplicate_active_student(db, profile["name"], student_id)

        flash("Aluno cadastrado e atribuído ao mentor.", "success")
        if duplicate:
            flash(DUPLICATE_STUDENT_WARNING, "warning")
        return redirect(url_for("student_details", student_id=student_id))

    @app.get("/alunos/<int:student_id>")
    def student_details(student_id):
        db = get_db()
        supervisor = g.account["role"] == "supervisor"
        assignments = db.execute("""
            WITH RECURSIVE linked(id) AS (
                SELECT id FROM demo_students WHERE id=?
                UNION ALL
                SELECT s.id FROM demo_students s JOIN linked l ON s.merged_into=l.id WHERE ?
            )
            SELECT a.id, a.student_id, a.ended_at, a.demo_activity, m.name AS mentor, s.name AS student,
                   s.country, s.student_group, s.group_needs_review, s.phone, s.email, s.program, s.notes, s.merged_into,
                   d.week_start AS drop_week, d.reason AS drop_reason
            FROM assignments a JOIN accounts m ON a.mentor_id=m.id
            JOIN demo_students s ON a.student_id=s.id
            LEFT JOIN pilot_drops d ON d.assignment_id=a.id
            WHERE a.student_id IN (SELECT id FROM linked) AND (? OR a.mentor_id=?)
            ORDER BY CASE WHEN a.student_id=? THEN 0 ELSE 1 END, a.id DESC
        """, (student_id, supervisor, supervisor, g.account["id"], student_id)).fetchall()
        if not assignments:
            abort(404)
        mentors = active_mentors(db) if supervisor else []
        duplicates = merge_candidates(db, assignments[0]) if supervisor else []
        return render_template(
            "pilot/student.html", student_id=student_id, assignments=assignments,
            supervisor=supervisor, mentors=mentors, duplicates=duplicates, student_groups=STUDENT_GROUPS,
            weekly_history=assignment_history(db, assignments),
            campaign_history=assignment_campaign_history(db, assignments), send_statuses=SEND_STATUSES,
            outreach_week=current_week().isoformat(),
            weekly_return=weekly_return_url(),
            outreach_types=OUTREACH_TYPES, response_statuses=RESPONSE_STATUSES,
            follow_up_types=FOLLOW_UP_TYPES, documentation_fields=DOCUMENTATION_FIELDS,
        )

    @app.post("/alunos/<int:student_id>/identificacao")
    def update_student_identification(student_id):
        db = get_db()
        destination = url_for("student_details", student_id=student_id, from_weekly=weekly_return_url())
        with db.transaction():
            if g.account["role"] == "supervisor":
                country = " ".join(request.form.get("country", "").split())
                if len(country) > 80:
                    flash("Informe um país com até 80 caracteres.", "error")
                    return redirect(destination)
                changed = db.execute(
                    "UPDATE demo_students SET country=? WHERE id=? AND merged_into IS NULL", (country, student_id),
                ).rowcount
            else:
                mentor_id = g.account["id"]
                assignment_id = request.form.get("assignment_id", type=int)
                student_group = request.form.get("student_group")
                if student_group not in STUDENT_GROUPS:
                    abort(400)
                changed = db.execute("""
                    UPDATE demo_students SET student_group=?, group_needs_review=0
                    WHERE id=? AND merged_into IS NULL AND EXISTS (
                        SELECT 1 FROM assignments a JOIN accounts m ON m.id=a.mentor_id AND m.enabled=1
                        WHERE a.id=? AND a.student_id=demo_students.id AND a.mentor_id=? AND a.ended_at IS NULL
                    )
                """, (student_group, student_id, assignment_id, mentor_id)).rowcount
                if changed:
                    remove_pending_outside_audience(db, assignment_id=assignment_id)
                    attach_to_open_campaigns(db, assignment_id, mentor_id)
            if not changed:
                abort(404)
        flash("Identificação do aluno atualizada.", "success")
        return redirect(destination)

    @app.post("/alunos/<int:student_id>/transferir")
    def transfer(student_id):
        if g.account["role"] != "supervisor":
            abort(403)
        mentor = request.form.get("mentor", type=int)
        db = get_db()
        with db.transaction():
            assignment = db.execute(
                "SELECT id, mentor_id FROM assignments WHERE student_id=? AND ended_at IS NULL", (student_id,)
            ).fetchone()
            if not assignment:
                abort(404)
            if not active_mentor(db, mentor):
                abort(400)
            if mentor != assignment["mentor_id"]:
                db.execute("UPDATE assignments SET ended_at=? WHERE id=?", (utc_timestamp(), assignment["id"]))
                assign_student(db, student_id, mentor)
                flash("Aluno transferido.", "success")
        return redirect(url_for("student_details", student_id=student_id))

    @app.post("/convites")
    def invite():
        if g.account["role"] != "supervisor":
            abort(403)
        email = request.form.get("email", "").strip().casefold()
        name = request.form.get("name", "").strip()
        if not name or len(name) > 100 or len(email) > 254 or not EMAIL.fullmatch(email):
            abort(400)
        db = get_db()
        with db.transaction():
            created = db.execute(
                "INSERT INTO accounts(email, name, role) VALUES (?, ?, 'mentor') ON CONFLICT(email) DO NOTHING",
                (email, name),
            ).rowcount
        if created:
            flash("Convite cadastrado. Compartilhe o endereço de acesso com o mentor.", "success")
        else:
            flash("Já existe uma conta com esse e-mail.", "error")
        return redirect(url_for("portfolio"))

    @app.post("/mentores/<int:mentor_id>/desativar")
    def disable_mentor(mentor_id):
        if g.account["role"] != "supervisor":
            abort(403)
        db = get_db()
        with db.transaction():
            changed = db.execute(
                "UPDATE accounts SET enabled=0 WHERE id=? AND role='mentor' AND enabled=1", (mentor_id,)
            ).rowcount
        if not changed:
            abort(404)
        flash("Acesso do mentor desativado.", "success")
        return redirect(url_for("portfolio"))

    register_pilot_weekly(app, get_db, list_campaigns, weekly_campaign_coverage)
    register_pilot_drops(app, get_db)
    register_pilot_board(app, get_db, current_week)
    register_pilot_students(app, get_db)
    register_pilot_import(app, get_db)
    register_pilot_campaigns(app, get_db)
    return app


def seed_pilot(db, config):
    accounts = [
        (config["PILOT_SUPERVISOR"], "Supervisora do piloto", "supervisor"),
        (config["PILOT_MENTOR_ONE"], "Mentor 1", "mentor"),
        (config["PILOT_MENTOR_TWO"], "Mentor 2", "mentor"),
    ]
    emails = [email.strip().casefold() for email, _, _ in accounts]
    if len(set(emails)) != 3 or any(not EMAIL.fullmatch(email) or len(email) > 254 for email in emails):
        raise ValueError("Configure três e-mails distintos para a supervisora e os dois mentores.")
    db.executemany(
        "INSERT INTO accounts(email, name, role) VALUES (?, ?, ?)",
        [(email, name, role) for email, (_, name, role) in zip(emails, accounts)],
    )

    for name, email, activity in (
        ("Ana Exemplo", emails[1], "Follow-up fictício registrado pelo Mentor 1."),
        ("Bruno Exemplo", emails[2], "Outreach fictício registrado pelo Mentor 2."),
    ):
        student = db.execute(
            "INSERT INTO demo_students(name, program) VALUES (?, ?) RETURNING id", (name, "BYU MLP"),
        ).fetchone()["id"]
        db.execute(
            """INSERT INTO assignments(student_id, mentor_id, demo_activity)
               SELECT ?, id, ? FROM accounts WHERE email=?""",
            (student, activity, email),
        )
