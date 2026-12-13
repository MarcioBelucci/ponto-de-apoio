"""Registro e consulta das desistências de alunos."""

from datetime import date, datetime

from flask import flash, redirect, render_template, request, url_for

from ponto_apoio.database import get_db
from ponto_apoio.pagination import paginate
from ponto_apoio.services.students import archive_student, list_active_students
from ponto_apoio.services.weekly_goals import monday


DROP_REASONS = (
    "Gathering",
    "Financeiro",
    "Problemas emocionais",
    "Problemas técnicos do portal",
    "Falta de recurso tecnológico",
    "Dificuldade de adaptação",
    "Não quis relatar",
    "Outro",
)


def register_drop_routes(app):
    @app.get("/drops")
    def drops():
        db = get_db()
        history = db.execute("""
            SELECT student_drops.week_start, student_drops.reason, students.id AS student_id, students.full_name
            FROM student_drops JOIN students ON students.id=student_drops.student_id
            ORDER BY student_drops.week_start DESC, student_drops.id DESC
        """).fetchall()
        page_rows, total, page, pages = paginate(history, request.args.get("page", type=int))
        today = date.today()
        return render_template(
            "drops.html", students=list_active_students(db), reasons=DROP_REASONS,
            current_week=monday(today).isoformat(), today=today.isoformat(),
            drops=page_rows, total=total, page=page, pages=pages,
        )

    @app.post("/drops")
    def record_drop():
        student_id = request.form.get("student_id", type=int)
        reason = request.form.get("reason", "")
        try:
            selected_date = date.fromisoformat(request.form.get("week", ""))
        except ValueError:
            selected_date = None

        if not student_id or reason not in DROP_REASONS or not selected_date or selected_date > date.today():
            flash("Selecione um aluno, uma data válida e um motivo da lista.", "error")
            return redirect(url_for("drops"))

        db = get_db()
        with db:
            if not archive_student(db, student_id, datetime.now().isoformat(timespec="seconds")):
                flash("Selecione um aluno ativo para registrar a desistência.", "error")
                return redirect(url_for("drops"))
            db.execute(
                "INSERT INTO student_drops (student_id, week_start, reason) VALUES (?, ?, ?)",
                (student_id, monday(selected_date).isoformat(), reason),
            )
        flash("Desistência registrada. O aluno foi arquivado.", "success")
        return redirect(url_for("drops"))
