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
        supervisor = g.account["role"] == "supervisor"
        mentor_id = g.account["id"]
        db = get_db()
        today = datetime.now(BRASILIA).date()
        if request.method == "POST":
            if supervisor:
                abort(403)
            return record_drop(db, today, mentor_id)

        assignments, mentors, filters = [], [], {}
        start, end = None, None
        valid_period = True
        if supervisor:
            mentors = db.execute("""
                SELECT id, name FROM accounts WHERE role='mentor' ORDER BY name COLLATE NOCASE, id
            """).fetchall()
            if request.args.get("mentor"):
                mentor_id = request.args.get("mentor", type=int)
                if any(mentor["id"] == mentor_id for mentor in mentors):
                    filters["mentor"] = mentor_id
                else:
                    flash("Selecione um mentor da lista.", "error")
                    valid_period = False
            else:
                mentor_id = None
            filters.update({
                key: request.args[key] for key in ("week", "block_start", "block_end") if request.args.get(key)
            })
            try:
                start, end = report_period(filters)
            except ValueError as exc:
                flash(str(exc), "error")
                valid_period = False
        else:
            assignments = db.execute("""
                SELECT a.id, s.name AS student
                FROM assignments a JOIN demo_students s ON s.id=a.student_id
                WHERE a.mentor_id=? AND a.ended_at IS NULL
                ORDER BY s.name COLLATE NOCASE, a.id
            """, (mentor_id,)).fetchall()

        drops = db.execute("""
            SELECT d.week_start, d.reason, s.id AS student_id, s.name AS student, m.name AS mentor
            FROM pilot_drops d
            JOIN assignments a ON a.id=d.assignment_id
            JOIN demo_students s ON s.id=a.student_id
            JOIN accounts m ON m.id=a.mentor_id
            WHERE (:mentor IS NULL OR a.mentor_id=:mentor)
              AND (:start IS NULL OR d.week_start>=:start)
              AND (:end IS NULL OR d.week_start<=:end)
            ORDER BY d.week_start DESC, a.ended_at DESC, d.assignment_id DESC
        """, {"mentor": mentor_id, "start": start, "end": end}).fetchall() if valid_period else []
        rows, total, page, pages = paginate(drops, request.args.get("page", type=int))
        return render_template(
            "pilot/drops.html", supervisor=supervisor, assignments=assignments, reasons=DROP_REASONS,
            mentors=mentors, filters=filters, drops=rows, total=total,
            current_week=monday(today).isoformat(), today=today.isoformat(), page=page, pages=pages,
        )


def report_period(filters):
    try:
        week = date.fromisoformat(filters["week"]) if "week" in filters else None
        start = date.fromisoformat(filters["block_start"]) if "block_start" in filters else None
        end = date.fromisoformat(filters["block_end"]) if "block_end" in filters else None
    except ValueError as exc:
        raise ValueError("Informe datas válidas nos filtros de semana e bloco.") from exc
    if (start is None) != (end is None) or (start and start > end):
        raise ValueError("Informe o início e o fim do bloco, em ordem.")

    # Drops record the week, so a block includes every week touching its interval.
    if start:
        start, end = monday(start), monday(end)
    if week:
        week = monday(week)
        start = max(week, start) if start else week
        end = min(week, end) if end else week
    return start.isoformat() if start else None, end.isoformat() if end else None


def record_drop(db, today, mentor_id):
    destination = url_for("pilot_drops")
    assignment_id = request.form.get("assignment_id", "")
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
            """
            SELECT a.started_at FROM assignments a
            JOIN accounts m ON m.id=a.mentor_id AND m.enabled=1
            WHERE a.id=? AND a.mentor_id=? AND a.ended_at IS NULL
            """, (assignment_id, mentor_id),
        ).fetchone()
        if not assignment:
            flash("A atribuição não está ativa na sua carteira.", "error")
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
