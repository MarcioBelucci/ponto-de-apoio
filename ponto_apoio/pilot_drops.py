"""Encerramento de atribuições por desistência no piloto compartilhado."""

from datetime import date, datetime, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for

from ponto_apoio.pagination import paginate
from ponto_apoio.pilot_weekly import BRASILIA
from ponto_apoio.routes.drops import DROP_REASONS
from ponto_apoio.services.weekly_goals import monday


SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_drops (
    assignment_id INTEGER PRIMARY KEY REFERENCES assignments(id),
    week_start TEXT NOT NULL,
    reason TEXT NOT NULL
);
"""


def register_pilot_drops(app, get_db):
    @app.route("/drops", methods=["GET", "POST"])
    def pilot_drops():
        if g.account["role"] != "supervisor":
            abort(403)
        db = get_db()
        today = datetime.now(BRASILIA).date()
        if request.method == "POST":
            return record_drop(db, today)

        assignments = db.execute("""
            SELECT a.id, s.name AS student, m.name AS mentor
            FROM assignments a
            JOIN demo_students s ON s.id=a.student_id
            JOIN accounts m ON m.id=a.mentor_id
            WHERE a.ended_at IS NULL
            ORDER BY s.name COLLATE NOCASE, a.id
        """).fetchall()
        drops = db.execute("""
            SELECT d.week_start, d.reason, s.id AS student_id, s.name AS student, m.name AS mentor
            FROM pilot_drops d
            JOIN assignments a ON a.id=d.assignment_id
            JOIN demo_students s ON s.id=a.student_id
            JOIN accounts m ON m.id=a.mentor_id
            ORDER BY d.week_start DESC, a.ended_at DESC, d.assignment_id DESC
        """).fetchall()
        rows, _, page, pages = paginate(drops, request.args.get("page", type=int))
        return render_template(
            "pilot/drops.html", assignments=assignments, reasons=DROP_REASONS, drops=rows,
            current_week=monday(today).isoformat(), today=today.isoformat(), page=page, pages=pages,
        )


def record_drop(db, today):
    destination = url_for("pilot_drops")
    assignment_id = request.form.get("assignment_id", type=int)
    reason = request.form.get("reason", "")
    try:
        selected_date = date.fromisoformat(request.form.get("week", ""))
    except ValueError:
        selected_date = None
    if not assignment_id or reason not in DROP_REASONS or not selected_date or selected_date > today:
        flash("Selecione um aluno, uma data válida e um motivo da lista.", "error")
        return redirect(destination)

    week = monday(selected_date)
    with db:
        db.execute("BEGIN IMMEDIATE")
        assignment = db.execute(
            "SELECT started_at FROM assignments WHERE id=? AND ended_at IS NULL", (assignment_id,),
        ).fetchone()
        if not assignment:
            flash("A atribuição já foi encerrada. Confira a carteira atual do aluno.", "error")
            return redirect(destination)

        started = datetime.fromisoformat(assignment["started_at"]).replace(tzinfo=timezone.utc)
        if week < monday(started.astimezone(BRASILIA).date()):
            flash("A semana da desistência não pode ser anterior à semana da atribuição.", "error")
            return redirect(destination)

        db.execute("UPDATE assignments SET ended_at=CURRENT_TIMESTAMP WHERE id=?", (assignment_id,))
        db.execute(
            "INSERT INTO pilot_drops(assignment_id, week_start, reason) VALUES (?, ?, ?)",
            (assignment_id, week.isoformat(), reason),
        )
    flash("Desistência registrada. A atribuição foi encerrada.", "success")
    return redirect(destination)
