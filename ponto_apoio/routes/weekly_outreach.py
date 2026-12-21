"""Consulta e atualização do acompanhamento semanal."""

from datetime import date, timedelta

from flask import flash, jsonify, redirect, render_template, request, url_for

from ponto_apoio.database import get_db
from ponto_apoio.pagination import paginate
from ponto_apoio.services.students import normalize_search
from ponto_apoio.services.weekly_goals import FOLLOW_UP_TYPES, GOAL_DAYS, ensure_week, monday, week_summary
from ponto_apoio.services.weekly_outreach import (
    DOCUMENTATION_FIELDS, OUTREACH_TYPES, RESPONSE_STATUSES, list_weekly_outreach,
    set_documentation, set_follow_up, set_outreach_type, set_response_status,
)


WEEKLY_PAGE_SIZES = (20, 50)
WEEKLY_CHOICE_TONES = {
    "outreach_type": {"weekly": "red", "personalized": "yellow", "ra": "green"},
    "response_status": {"impactful": "yellow", "unanswered": "blue", "thanks": "red", "moderate": "lilac"},
    "follow_up_day": {0: "yellow", 1: "yellow", 2: "blue", 3: "red", 4: "lilac"},
}


WEEKLY_FILTERS = {
    "outreach": ("Outreach principal", "outreach_type", {"none": "Sem registro", **OUTREACH_TYPES}),
    "response": ("Status da conversa", "response_status", {"none": "Sem status registrado", **RESPONSE_STATUSES}),
    "follow_up": ("Follow-up", "follow_up_day", {
        "none": "Sem follow-up",
        "any": "Qualquer follow-up registrado",
        **{str(day): label for day, label in FOLLOW_UP_TYPES.items()},
    }),
    "documentation_pending": ("Documentação pendente", None, DOCUMENTATION_FIELDS),
}


def selected_filters(params):
    return {name: params[name] for name, (_, _, options) in WEEKLY_FILTERS.items() if params.get(name) in options}


def matches_filters(student, filters):
    for name, selected in filters.items():
        if name == "documentation_pending":
            if student[selected]:
                return False
            continue

        value = student[WEEKLY_FILTERS[name][1]]
        if selected == "any":
            if value is None:
                return False
        elif selected != ("none" if value is None else str(value)):
            return False
    return True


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
        filters = selected_filters(request.args)
        filtered = [
            row for row in rows
            if matches_filters(row, filters)
            and all(term in normalize_search(row["full_name"]) for term in terms)
        ]
        page_size = request.args.get("page_size", type=int)
        if page_size not in WEEKLY_PAGE_SIZES:
            page_size = WEEKLY_PAGE_SIZES[0]
        students, total, page, pages = paginate(filtered, request.args.get("page", type=int), per_page=page_size)
        return render_template(
            "weekly_outreach.html", students=students, week=week, current_week=current_week,
            previous_week=previous_week, next_week=next_week, outreach_types=OUTREACH_TYPES,
            response_statuses=RESPONSE_STATUSES, follow_up_types=FOLLOW_UP_TYPES,
            documentation_fields=DOCUMENTATION_FIELDS, search=search, total=total, page=page, pages=pages,
            filter_options=WEEKLY_FILTERS, filters=filters, student_count=len(rows),
            page_size=page_size, page_sizes=WEEKLY_PAGE_SIZES, field_tones=WEEKLY_CHOICE_TONES,
        )

    @app.post("/weekly-outreach/<int:student_id>")
    def update_weekly_outreach(student_id):
        week = monday(date.today())
        page_size = request.form.get("page_size", type=int)
        destination = url_for(
            "weekly_outreach", q=request.form.get("q"), page=request.form.get("page"),
            page_size=page_size if page_size in WEEKLY_PAGE_SIZES[1:] else None, **selected_filters(request.form),
        )

        def result(message, status=200):
            if request.accept_mimetypes.best_match(["text/html", "application/json"]) == "application/json":
                return jsonify(message=message), status
            flash(message, "success" if status == 200 else "error")
            return redirect(destination)

        if request.form.get("week") != week.isoformat():
            return result("A semana mudou. Atualize a página para continuar.", 409)

        outreach_type = request.form.get("outreach_type")
        response_status = request.form.get("response_status")
        follow_up = request.form.get("follow_up_day")
        documentation = request.form.get("documentation")
        documented = request.form.get("documented")
        invalid = "Seleção inválida para o acompanhamento."
        if sum(value is not None for value in (outreach_type, response_status, follow_up, documentation)) != 1:
            return result(invalid, 400)

        db = get_db()
        follow_up_days = {str(day): day for day in FOLLOW_UP_TYPES}
        if outreach_type in OUTREACH_TYPES:
            changed = set_outreach_type(db, week, student_id, outreach_type)
        elif response_status in RESPONSE_STATUSES or response_status == "":
            changed = set_response_status(db, week, student_id, response_status or None)
        elif documentation in DOCUMENTATION_FIELDS and documented in (None, "1"):
            changed = set_documentation(db, week, student_id, documentation, documented == "1")
        elif follow_up in follow_up_days or follow_up == "":
            day = follow_up_days.get(follow_up)
            if day in GOAL_DAYS:
                ensure_week(db, week)
                db.execute("BEGIN IMMEDIATE")
                goal = next(goal for goal in week_summary(db, week) if goal["day"] == day)
                already_counted = any(contact["student_id"] == student_id for contact in goal["contacts"])
                if goal["completed"] >= goal["target"] and not already_counted:
                    db.rollback()
                    return result(f"Meta de {goal['activity'].lower()} atingida.", 409)
            changed = set_follow_up(db, week, student_id, day)
        else:
            return result(invalid, 400)

        db.commit()
        if not changed:
            return result("Aluno ativo não encontrado.", 404)
        return result("Salvo.")
