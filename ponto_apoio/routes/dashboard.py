"""Rotas do painel inicial."""

from datetime import date, timedelta

from flask import flash, redirect, render_template, request, url_for

from ponto_apoio.database import get_db
from ponto_apoio.services.campaigns import list_campaigns, weekly_campaign_sends
from ponto_apoio.services.weekly_goals import (
    GOAL_DAYS, add_contact, ensure_week, monday, remove_contact, set_targets, week_summary,
)


def register_dashboard_routes(app):
    """Registra a página inicial e seus indicadores."""

    @app.route("/")
    def dashboard():
        db = get_db()
        today = date.today()
        current_week = monday(today)
        ensure_week(db, current_week)
        requested = request.args.get("week")
        try:
            week = monday(date.fromisoformat(requested)) if requested else current_week
        except ValueError:
            week = current_week
        if week > current_week:
            week = current_week
        if week == current_week:
            ensure_week(db, week)
        goals = week_summary(db, week)
        today_day = 0 if today.weekday() == 1 else today.weekday()
        today_goal = next((goal for goal in goals if goal["day"] == today_day), None)
        total_students = db.execute(
            "SELECT COUNT(*) FROM students WHERE active = 1"
        ).fetchone()[0]
        phone_ready = db.execute(
            """
            SELECT COUNT(*) FROM students
            WHERE active = 1 AND phone IS NOT NULL AND phone != ''
            """
        ).fetchone()[0]
        reached_students = {send["student_id"] for send in weekly_campaign_sends(db, current_week)}
        return render_template(
            "dashboard.html",
            weekly_reached=len(reached_students),
            total_students=total_students,
            phone_ready=phone_ready,
            campaigns=list_campaigns(db, limit=5),
            goals=goals,
            week=week,
            current_week=current_week,
            today_goal=today_goal,
            previous_week=week - timedelta(days=7),
            next_week=week + timedelta(days=7),
        )

    @app.post("/weekly-goals/contact")
    def add_weekly_contact():
        try:
            day = int(request.form.get("day", ""))
            student_id = int(request.form.get("student_id", ""))
            if day not in range(4) or student_id <= 0:
                raise ValueError
        except ValueError:
            flash("Não foi possível atualizar a atividade.", "error")
            return redirect(url_for("dashboard"))
        db = get_db()
        week = monday(date.today())
        ensure_week(db, week)
        changed = add_contact(db, week, day, student_id)
        db.commit()
        if not changed:
            flash("Meta já atingida, aluno inválido ou já registrado nesta atividade da semana.", "error")
        else:
            flash("Contato registrado.", "success")
        return redirect(url_for("dashboard") + "#weekly-goals")

    @app.post('/weekly-goals/contact/<int:contact_id>/remove')
    def remove_weekly_contact(contact_id):
        db = get_db()
        changed = remove_contact(db, monday(date.today()), contact_id)
        db.commit()
        flash("Registro removido." if changed else "Registro não encontrado nesta semana.", "success" if changed else "error")
        return redirect(url_for("dashboard") + "#weekly-goals")

    @app.post("/weekly-goals/targets")
    def update_weekly_targets():
        try:
            targets = {day: int(request.form.get(f"target_{day}", "")) for day in GOAL_DAYS}
            if any(not 0 <= target <= (1998 if day == 0 else 999) for day, target in targets.items()):
                raise ValueError
        except ValueError:
            flash("Informe até 1.998 para personalizados e até 999 para as outras metas.", "error")
            return redirect(url_for("dashboard") + "#weekly-goals")
        db = get_db()
        week = monday(date.today())
        ensure_week(db, week)
        db.execute("BEGIN IMMEDIATE")
        for goal in week_summary(db, week):
            if targets[goal["day"]] < goal["completed"]:
                db.rollback()
                flash(f"A meta de {goal['activity'].lower()} não pode ficar abaixo dos {goal['completed']} registros já feitos.", "error")
                return redirect(url_for("dashboard") + "#weekly-goals")
        set_targets(db, week, targets)
        db.commit()
        flash("Metas desta semana atualizadas.", "success")
        return redirect(url_for("dashboard") + "#weekly-goals")
