"""Consulta e atualização do acompanhamento semanal."""

from datetime import date, timedelta

from flask import flash, redirect, render_template, request, url_for

from ponto_apoio.database import get_db
from ponto_apoio.pagination import paginate
from ponto_apoio.services.students import normalize_search
from ponto_apoio.services.weekly_goals import monday
from ponto_apoio.services.weekly_outreach import (
    OUTREACH_TYPES, RESPONSE_STATUSES, list_weekly_outreach, set_outreach_type, set_response_status,
)


def register_weekly_outreach_routes(app):
    @app.get("/weekly-outreach")
    def weekly_outreach():
        current_week = monday(date.today())
        try:
            week = min(monday(date.fromisoformat(request.args["week"])), current_week)
        except (KeyError, ValueError, OverflowError):
            week = current_week
        # Keep navigation within the supported range of dates.
        previous_week = week - timedelta(weeks=1) if week.toordinal() > 7 else None
        next_week = week + timedelta(weeks=1) if week < current_week else None
        search = request.args.get("q", "").strip()
        terms = normalize_search(search).split()
        rows = list_weekly_outreach(get_db(), week, week == current_week)
        filtered = [row for row in rows if all(term in normalize_search(row["full_name"]) for term in terms)]
        students, total, page, pages = paginate(filtered, request.args.get("page", type=int))
        return render_template(
            "weekly_outreach.html", students=students, week=week, current_week=current_week,
            previous_week=previous_week, next_week=next_week, outreach_types=OUTREACH_TYPES,
            response_statuses=RESPONSE_STATUSES, search=search, total=total, page=page, pages=pages,
        )

    @app.post("/weekly-outreach/<int:student_id>")
    def update_weekly_outreach(student_id):
        week = monday(date.today())
        destination = url_for("weekly_outreach", q=request.form.get("q"), page=request.form.get("page"))
        if request.form.get("week") != week.isoformat():
            flash("A semana mudou. Confira os registros da semana atual antes de continuar.", "error")
            return redirect(destination)

        outreach_type = request.form.get("outreach_type")
        response_status = request.form.get("response_status")
        db = get_db()
        if outreach_type in OUTREACH_TYPES and response_status is None:
            changed = set_outreach_type(db, week, student_id, outreach_type)
        elif outreach_type is None and (response_status in RESPONSE_STATUSES or response_status == ""):
            changed = set_response_status(db, week, student_id, response_status or None)
        else:
            flash("Escolha um tipo de outreach ou um status de conversa válido.", "error")
            return redirect(destination)

        db.commit()
        flash("Registro atualizado." if changed else "Aluno ativo não encontrado.",
              "success" if changed else "error")
        return redirect(destination)
