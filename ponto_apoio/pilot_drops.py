"""Encerramento de atribuições por desistência no piloto compartilhado."""

from collections import Counter
import csv
from datetime import date, datetime, timezone
import io

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for

from ponto_apoio.pagination import paginate
from ponto_apoio.pilot_db import utc_timestamp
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
ACADEMIC_FIELDS = {
    "academic_year": "INTEGER CHECK(academic_year BETWEEN 2000 AND 9999)",
    "academic_block": "INTEGER CHECK(academic_block BETWEEN 1 AND 6)",
    "academic_week": "INTEGER CHECK(academic_week BETWEEN -2 AND 7)",
}


def migrate_drop_period(db):
    columns = {column[0] for column in db.execute("SELECT * FROM pilot_drops LIMIT 0").description}
    for column, definition in ACADEMIC_FIELDS.items():
        if column not in columns:
            db.execute(f"ALTER TABLE pilot_drops ADD COLUMN {column} {definition}")


def academic_options(today):
    return {
        "academic_year": ("Ano", range(today.year + 1, 1999, -1)),
        "academic_block": ("Bloco", range(1, 7)),
        "academic_week": ("Semana do bloco", range(-2, 8)),
    }


def academic_period(form, options, *, required=False):
    period = {}
    for field, (label, choices) in options.items():
        raw = form.get(field, "")
        if not raw and not required:
            continue
        value = form.get(field, type=int)
        if value not in choices:
            raise ValueError(f"Selecione um valor válido para {label.lower()}.")
        period[field] = value
    return period


def register_pilot_drops(app, get_db):
    @app.route("/drops", methods=["GET", "POST"])
    def pilot_drops():
        supervisor = g.account["role"] == "supervisor"
        mentor_id = g.account["id"]
        db = get_db()
        today = datetime.now(BRASILIA).date()
        options = academic_options(today)
        if request.method == "POST":
            if supervisor:
                abort(403)
            return record_drop(db, today, mentor_id)

        download = request.args.get("export") == "csv"
        if download and not supervisor:
            abort(403)
        assignments, mentors, filters = [], [], {}
        start, end = None, None
        valid_period = True
        if supervisor:
            mentors = db.execute("""
                SELECT id, name FROM accounts WHERE role='mentor' ORDER BY LOWER(name), id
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
                ORDER BY LOWER(s.name), a.id
            """, (mentor_id,)).fetchall()

        reason = request.args.get("reason", "") if supervisor else ""
        try:
            period = academic_period(request.args, options) if supervisor else {}
            filters.update(period)
        except ValueError as exc:
            flash(str(exc), "error")
            valid_period = False
            period = {}
        if reason:
            if reason not in DROP_REASONS:
                flash("Selecione um motivo da lista.", "error")
                valid_period = False
            filters["reason"] = reason
        country = request.args.get("country", "").strip() if supervisor else ""
        if country:
            filters["country"] = country
        countries = [row["country"] for row in db.execute("""
            SELECT DISTINCT TRIM(s.country) AS country FROM demo_students s
            JOIN assignments a ON a.student_id=s.id JOIN pilot_drops d ON d.assignment_id=a.id
            ORDER BY country
        """)] if supervisor else []
        country_filter = "" if country == "missing" else country or None
        drops = db.execute("""
            SELECT d.week_start, d.reason, s.id AS student_id, s.name AS student, m.name AS mentor,
                   TRIM(s.country) AS country, d.academic_year, d.academic_block, d.academic_week
            FROM pilot_drops d
            JOIN assignments a ON a.id=d.assignment_id
            JOIN demo_students s ON s.id=a.student_id
            JOIN accounts m ON m.id=a.mentor_id
            WHERE a.mentor_id=COALESCE(?, a.mentor_id)
              AND d.week_start>=COALESCE(?, d.week_start)
              AND d.week_start<=COALESCE(?, d.week_start)
              AND d.reason=COALESCE(?, d.reason)
              AND LOWER(TRIM(s.country))=COALESCE(LOWER(?), LOWER(TRIM(s.country)))
              AND COALESCE(d.academic_year, 0)=COALESCE(?, COALESCE(d.academic_year, 0))
              AND COALESCE(d.academic_block, 0)=COALESCE(?, COALESCE(d.academic_block, 0))
              AND COALESCE(d.academic_week, -3)=COALESCE(?, COALESCE(d.academic_week, -3))
            ORDER BY d.week_start DESC, a.ended_at DESC, d.assignment_id DESC
        """, (mentor_id, start, end, reason or None, country_filter,
              *(period.get(field) for field in options))).fetchall() if valid_period else []
        if download:
            if not valid_period:
                abort(400)
            return export_drops(drops)
        rows, total, page, pages = paginate(drops, request.args.get("page", type=int))
        breakdown = Counter((drop["country"] or "Sem país", drop["reason"]) for drop in drops) if supervisor else {}
        return render_template(
            "pilot/drops.html", supervisor=supervisor, assignments=assignments, reasons=DROP_REASONS,
            mentors=mentors, countries=countries, filters=filters, drops=rows, total=total,
            breakdown=sorted(breakdown.items()), valid_period=valid_period,
            current_week=monday(today).isoformat(), today=today.isoformat(), page=page, pages=pages,
            academic_options=options, current_year=today.year,
        )


def export_drops(drops):
    def spreadsheet_text(value):
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value

    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Aluno", "Mentor", "País", "Semana iniciada em", "Motivo", "Ano", "Bloco", "Semana do bloco"])
    writer.writerows(
        [spreadsheet_text(drop[key]) for key in ("student", "mentor", "country", "week_start", "reason")]
        + [drop[field] for field in ACADEMIC_FIELDS]
        for drop in drops
    )
    return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                     as_attachment=True, download_name="relatorio-drops.csv")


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
    assignment_id = request.form.get("assignment_id", type=int)
    reason = request.form.get("reason", "")
    try:
        selected_date = date.fromisoformat(request.form.get("week", ""))
    except ValueError:
        selected_date = None
    if not assignment_id or reason not in DROP_REASONS or not selected_date or selected_date > today:
        flash("Selecione um aluno, uma data válida e um motivo da lista.", "error")
        return redirect(destination)
    try:
        period = academic_period(request.form, academic_options(today), required=True)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(destination)

    week = monday(selected_date)
    with db.transaction():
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

        db.execute("UPDATE assignments SET ended_at=? WHERE id=?", (utc_timestamp(), assignment_id))
        db.execute(
            """INSERT INTO pilot_drops(assignment_id, week_start, reason, academic_year, academic_block, academic_week)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (assignment_id, week.isoformat(), reason, *(period[field] for field in ACADEMIC_FIELDS)),
        )
    flash("Desistência registrada. A atribuição foi encerrada.", "success")
    return redirect(destination)
