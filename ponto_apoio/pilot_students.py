"""Cadastro e ciclo de vida dos alunos no piloto compartilhado."""

from flask import abort, flash, g, redirect, request, url_for

from ponto_apoio.pilot_campaigns import attach_to_open_campaigns
from ponto_apoio.pilot_db import utc_timestamp
from ponto_apoio.pilot_weekly import weekly_return_url
from ponto_apoio.services.students import clean_phone, valid_student_email


DUPLICATE_STUDENT_WARNING = (
    "Já existe outro aluno ativo com esse nome. Confira se os cadastros são de pessoas diferentes."
)


def student_profile(values):
    fields = {
        "name": " ".join(values.get("name", "").split()),
        "country": " ".join(values.get("country", "").split()),
        "phone": clean_phone(values.get("phone", "")),
        "email": values.get("email", "").strip(),
        "program": " ".join(values.get("program", "").split()) or "BYU MLP",
        "notes": values.get("notes", "").strip(),
    }
    for field, label, limit in (
        ("name", "nome", 100), ("country", "país", 80), ("phone", "telefone", 40),
        ("email", "e-mail", 254), ("program", "programa", 100), ("notes", "observações", 2000),
    ):
        if len(fields[field]) > limit:
            raise ValueError(f"Confira o campo {label}. O limite é de {limit} caracteres.")
    if not fields["name"]:
        raise ValueError("Informe o nome completo do aluno.")
    if fields["email"] and not valid_student_email(fields["email"]):
        raise ValueError("Informe um e-mail válido.")
    return fields


def active_mentors(db):
    return db.execute(
        "SELECT id, name FROM accounts WHERE role='mentor' AND enabled=1 ORDER BY LOWER(name), id",
    ).fetchall()


def active_mentor(db, mentor_id):
    return db.execute(
        "SELECT 1 FROM accounts WHERE id=? AND role='mentor' AND enabled=1", (mentor_id,),
    ).fetchone() is not None


def assign_student(db, student_id, mentor_id):
    assignment = db.execute(
        "INSERT INTO assignments(student_id, mentor_id) VALUES (?, ?) RETURNING id", (student_id, mentor_id),
    ).fetchone()
    attach_to_open_campaigns(db, assignment["id"], mentor_id)


def insert_student(db, profile, mentor_id, *, student_group=""):
    student = db.execute("""
        INSERT INTO demo_students(name, country, phone, email, program, notes, student_group)
        VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id
    """, (*[profile[field] for field in ("name", "country", "phone", "email", "program", "notes")],
          student_group)).fetchone()
    assign_student(db, student["id"], mentor_id)
    return student["id"]


def student_name_key(name):
    return " ".join(name.split()).casefold()


def active_students_with_name(db, name, *, mentor_id=None):
    """Busca nomes em atribuições ativas dentro do escopo informado."""
    key = student_name_key(name)
    students = db.execute("""
        SELECT s.id, s.name, m.name AS mentor
        FROM demo_students s JOIN assignments a ON a.student_id=s.id AND a.ended_at IS NULL
        JOIN accounts m ON m.id=a.mentor_id
        WHERE s.merged_into IS NULL AND (? OR a.mentor_id=?)
        ORDER BY LOWER(s.name), s.id
    """, (mentor_id is None, mentor_id))
    return [row for row in students if student_name_key(row["name"]) == key]


def has_duplicate_active_student(db, name, student_id, *, mentor_id=None):
    return any(row["id"] != student_id for row in active_students_with_name(db, name, mentor_id=mentor_id))


def merge_candidates(db, source):
    if source["merged_into"] or not source["ended_at"]:
        return []
    return active_students_with_name(db, source["student"])


def register_pilot_students(app, get_db):
    def student_context(student_id):
        if g.account["role"] != "supervisor":
            abort(403)
        return get_db(), url_for("student_details", student_id=student_id)

    @app.post("/alunos/<int:student_id>/editar")
    def pilot_edit_student(student_id):
        db = get_db()
        weekly_return = weekly_return_url()
        destination = url_for("student_details", student_id=student_id, from_weekly=weekly_return)
        supervisor = g.account["role"] == "supervisor"
        with db.transaction():
            if not supervisor:
                assignment = db.execute("""
                    SELECT 1 FROM assignments a
                    JOIN demo_students s ON s.id=a.student_id AND s.merged_into IS NULL
                    JOIN accounts m ON m.id=a.mentor_id AND m.enabled=1
                    WHERE a.id=? AND a.student_id=? AND a.mentor_id=? AND a.ended_at IS NULL
                """, (request.form.get("assignment_id", type=int), student_id, g.account["id"])).fetchone()
                if not assignment:
                    abort(404)
            try:
                profile = student_profile(request.form)
            except ValueError as error:
                flash(str(error), "error")
                if not supervisor:
                    destination = url_for("student_details", student_id=student_id, editar=1, from_weekly=weekly_return)
                return redirect(destination)
            changed = db.execute("""
                UPDATE demo_students SET name=?, country=?, phone=?, email=?, program=?, notes=?
                WHERE id=? AND merged_into IS NULL
            """, (*profile.values(), student_id)).rowcount
            if not changed:
                abort(404)
            duplicate = has_duplicate_active_student(
                db, profile["name"], student_id, mentor_id=None if supervisor else g.account["id"],
            )
        flash("Cadastro atualizado.", "success")
        if duplicate:
            flash(DUPLICATE_STUDENT_WARNING, "warning")
        return redirect(destination)

    @app.post("/alunos/<int:student_id>/arquivar")
    def pilot_archive_student(student_id):
        db, destination = student_context(student_id)
        with db.transaction():
            changed = db.execute("""
                UPDATE assignments SET ended_at=?
                WHERE id=? AND student_id=? AND ended_at IS NULL
            """, (utc_timestamp(), request.form.get("assignment_id", type=int), student_id)).rowcount
        flash("Aluno arquivado." if changed else "A atribuição já foi encerrada.", "success" if changed else "error")
        return redirect(destination)

    @app.post("/alunos/<int:student_id>/reativar")
    def pilot_restore_student(student_id):
        db, destination = student_context(student_id)
        mentor = request.form.get("mentor", type=int)
        with db.transaction():
            eligible = db.execute("""
                SELECT 1 FROM demo_students s WHERE s.id=? AND s.merged_into IS NULL
                AND NOT EXISTS (SELECT 1 FROM assignments a WHERE a.student_id=s.id AND a.ended_at IS NULL)
            """, (student_id,)).fetchone()
            if not eligible or not active_mentor(db, mentor):
                flash("Escolha um mentor ativo para reativar um cadastro arquivado.", "error")
                return redirect(destination)
            assign_student(db, student_id, mentor)
        flash("Aluno reativado com uma nova atribuição.", "success")
        return redirect(destination)

    @app.post("/alunos/<int:student_id>/conciliar")
    def pilot_merge_students(student_id):
        db, destination = student_context(student_id)
        target = request.form.get("target", type=int)
        with db.transaction():
            source = db.execute("""
                SELECT s.name AS student, s.merged_into, MAX(a.ended_at) AS ended_at
                FROM demo_students s JOIN assignments a ON a.student_id=s.id
                WHERE s.id=? AND NOT EXISTS (
                    SELECT 1 FROM assignments active WHERE active.student_id=s.id AND active.ended_at IS NULL
                )
                GROUP BY s.id, s.name, s.merged_into
            """, (student_id,)).fetchone()
            if not source or not any(row["id"] == target for row in merge_candidates(db, source)):
                flash("Escolha um cadastro ativo de mesmo nome para conciliar.", "error")
                return redirect(destination)
            db.execute("UPDATE demo_students SET merged_into=? WHERE id=?", (target, student_id))
            db.execute("""
                UPDATE demo_students SET
                    phone=COALESCE(NULLIF(phone, ''), (SELECT phone FROM demo_students WHERE id=?)),
                    email=COALESCE(NULLIF(email, ''), (SELECT email FROM demo_students WHERE id=?)),
                    country=COALESCE(NULLIF(country, ''), (SELECT country FROM demo_students WHERE id=?))
                WHERE id=?
            """, (student_id, student_id, student_id, target))
        flash("Cadastros conciliados. O histórico original foi preservado.", "success")
        return redirect(url_for("student_details", student_id=target))
