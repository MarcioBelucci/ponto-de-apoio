"""Consulta e atualização do acompanhamento semanal."""

from datetime import date, timedelta

from flask import flash, jsonify, redirect, render_template, request, url_for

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
        def result(message, status=200):
            if request.accept_mimetypes.best_match(["text/html", "application/json"]) == "application/json":
                return jsonify(message=message), status
            flash(message, "success" if status == 200 else "error")
            return redirect(destination)

        if request.form.get("week") != week.isoformat():
            return result("A semana mudou. Atualize a página para continuar.", 409)

        outreach_type = request.form.get("outreach_type")
        response_status = request.form.get("response_status")
        db = get_db()
        if outreach_type in OUTREACH_TYPES and response_status is None:
            changed = set_outreach_type(db, week, student_id, outreach_type)
        elif outreach_type is None and (response_status in RESPONSE_STATUSES or response_status == ""):
            changed = set_response_status(db, week, student_id, response_status or None)
        else:
            return result("Escolha um tipo de outreach ou um status de conversa válido.", 400)

        db.commit()
        if not changed:
            return result("Aluno ativo não encontrado.", 404)
        return result("Salvo.")
