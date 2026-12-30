"""Acompanhamento e metas semanais do piloto por atribuição de aluno."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

from ponto_apoio.pagination import paginate
from ponto_apoio.pilot_board import list_kb_links, list_notices
from ponto_apoio.routes.weekly_outreach import WEEKLY_FILTERS, matches_filters, selected_filters
from ponto_apoio.services.students import normalize_search
from ponto_apoio.services.weekly_goals import monday
from ponto_apoio.services.weekly_outreach import DOCUMENTATION_FIELDS


SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_weekly_outreach (
    assignment_id INTEGER NOT NULL REFERENCES assignments(id),
    week_start TEXT NOT NULL,
    outreach_type TEXT CHECK(outreach_type IN ('weekly', 'ra', 'personalized')),
    response_status TEXT CHECK(response_status IN ('unanswered', 'thanks', 'moderate', 'impactful')),
    follow_up_day INTEGER CHECK(follow_up_day IN (0, 2, 3, 4)),
    doc_initial INTEGER NOT NULL DEFAULT 0 CHECK(doc_initial IN (0, 1)),
    doc_significant INTEGER NOT NULL DEFAULT 0 CHECK(doc_significant IN (0, 1)),
    doc_final INTEGER NOT NULL DEFAULT 0 CHECK(doc_final IN (0, 1)),
    PRIMARY KEY (assignment_id, week_start)
);
CREATE INDEX IF NOT EXISTS pilot_weekly_by_week ON pilot_weekly_outreach(week_start, assignment_id);
CREATE TABLE IF NOT EXISTS pilot_goal_targets (
    mentor_id INTEGER NOT NULL REFERENCES accounts(id),
    effective_week TEXT NOT NULL,
    day INTEGER NOT NULL CHECK(day IN (0, 2, 3)),
    target INTEGER NOT NULL CHECK(target >= 0),
    PRIMARY KEY (mentor_id, effective_week, day)
);
"""

WEEKLY_PAGE_SIZES = (20, 50)
GOALS = {0: ("Personalizados", 5), 2: ("Convites", 3), 3: ("Parabéns", 5)}
OUTREACH_TYPES = {
    "weekly": "Outreach Semanal",
    "ra": "RA",
    "personalized": "Pillar 1 - Outreach Personalizado",
}
RESPONSE_STATUSES = {
    "unanswered": "Não Respondeu",
    "thanks": "Obrigado",
    "moderate": "Significativa Moderada",
    "impactful": "Significativa de Impacto",
}
FOLLOW_UP_TYPES = {
    4: "Padrão",
    0: "Pillar 1 - Personalizado",
    2: "Pillar 2 - Convite à chamada de vídeo",
    3: "Pillar 3 - Mensagem de parabéns",
}
FIELD_TONES = {
    "outreach_type": {"weekly": "red", "ra": "green", "personalized": "yellow"},
    "response_status": {"unanswered": "blue", "thanks": "red", "moderate": "lilac", "impactful": "yellow"},
    "follow_up_day": {0: "yellow", 2: "blue", 3: "red", 4: "lilac"},
}
EDITABLE_OPTIONS = {
    "outreach_type": OUTREACH_TYPES,
    "response_status": RESPONSE_STATUSES,
    "follow_up_day": {str(day): label for day, label in FOLLOW_UP_TYPES.items()},
}
FILTER_OPTIONS = {
    name: (label, field, {**options, **EDITABLE_OPTIONS.get(field, {})})
    for name, (label, field, options) in WEEKLY_FILTERS.items()
}
# Assignment timestamps are stored in UTC; the pilot uses the Brasília week.
BRASILIA = timezone(timedelta(hours=-3))


def current_week():
    return monday(datetime.now(BRASILIA).date())


def week_bounds(week):
    return f"{week.isoformat()} 03:00:00", f"{(week + timedelta(weeks=1)).isoformat()} 03:00:00"


def requested_week(current):
    try:
        return min(monday(date.fromisoformat(request.args.get("week", ""))), current)
    except ValueError:
        return current


def weekly_return_url():
    """Restrict the student return link to the weekly view in this app."""
    target = request.args.get("from_weekly", "")
    try:
        parsed = urlsplit(target)
    except ValueError:
        return None
    weekly_path = url_for("pilot_weekly")
    if parsed.scheme or parsed.netloc or parsed.path != weekly_path:
        return None
    return f"{weekly_path}?{parsed.query}" if parsed.query else weekly_path


def mentor_goals(db, mentor_id, week):
    students = {day: [] for day in FOLLOW_UP_TYPES}
    for row in db.execute("""
        SELECT w.follow_up_day, s.id AS student_id, s.name, a.ended_at
        FROM pilot_weekly_outreach w JOIN assignments a ON a.id=w.assignment_id
        JOIN demo_students s ON s.id=a.student_id
        WHERE w.week_start=? AND a.mentor_id=? AND w.follow_up_day IS NOT NULL
        ORDER BY LOWER(s.name), a.id
    """, (week.isoformat(), mentor_id)):
        students[row["follow_up_day"]].append(dict(row))
    targets = {row["day"]: row["target"] for row in db.execute("""
        SELECT t.day, t.target FROM pilot_goal_targets t
        WHERE t.mentor_id=? AND t.effective_week=(
            SELECT MAX(h.effective_week) FROM pilot_goal_targets h
            WHERE h.mentor_id=t.mentor_id AND h.day=t.day AND h.effective_week<=?
        )
    """, (mentor_id, week.isoformat()))}
    goals = [
        dict(day=day, label=label, target=targets.get(day, default),
             completed=len(students[day]), students=students[day])
        for day, (label, default) in GOALS.items()
    ]
    return goals, sum(map(len, students.values()))


def list_mentors(db, week, current):
    start, end = week_bounds(week)
    return db.execute("""
        SELECT m.id, m.name, m.enabled FROM accounts m
        WHERE m.role='mentor' AND ((? AND m.enabled=1) OR EXISTS (
            SELECT 1 FROM assignments a WHERE a.mentor_id=m.id
            AND a.started_at < ? AND (a.ended_at IS NULL OR a.ended_at > ?)
        ))
        ORDER BY LOWER(m.name), m.id
    """, (week == current, end, start)).fetchall()


def list_assignments(db, mentor, week):
    start, end = week_bounds(week)
    return db.execute("""
        SELECT a.id, a.student_id, a.mentor_id, a.ended_at, s.name AS full_name, s.country, s.student_group, s.group_needs_review,
               w.outreach_type, w.response_status, w.follow_up_day,
               w.doc_initial, w.doc_significant, w.doc_final
        FROM assignments a JOIN demo_students s ON s.id=a.student_id
        LEFT JOIN pilot_weekly_outreach w ON w.assignment_id=a.id AND w.week_start=?
        WHERE a.mentor_id=COALESCE(?, a.mentor_id) AND a.started_at < ? AND (a.ended_at IS NULL OR a.ended_at > ?)
        ORDER BY LOWER(s.name), a.id DESC
    """, (week.isoformat(), mentor, end, start)).fetchall()


def significant_interactions(assignments):
    students = {}
    reached = set()
    for row in assignments:
        student_id = row["student_id"]
        students[student_id] = row["country"].strip() or "Sem país"
        if row["response_status"] in ("moderate", "impactful"):
            reached.add(student_id)
    countries = defaultdict(lambda: [0, 0])
    for student_id, country in students.items():
        countries[country][0] += student_id in reached
        countries[country][1] += 1
    return dict(reached=len(reached), total=len(students), countries=sorted(countries.items()))


def assignment_history(db, assignments):
    history = {a["id"]: [] for a in assignments}
    placeholders = ", ".join("?" for _ in assignments)
    for row in db.execute(
        f"""SELECT * FROM pilot_weekly_outreach WHERE assignment_id IN ({placeholders})
            ORDER BY week_start DESC""", tuple(history),
    ):
        history[row["assignment_id"]].append(row)
    return history


def save_weekly_field(db, assignment_id, week_start, field, value):
    db.execute(f"""
        INSERT INTO pilot_weekly_outreach (assignment_id, week_start, {field}) VALUES (?, ?, ?)
        ON CONFLICT (assignment_id, week_start) DO UPDATE SET {field}=excluded.{field}
    """, (assignment_id, week_start, value))


def register_pilot_weekly(app, get_db, list_campaigns, weekly_campaign_coverage):
    @app.get("/acompanhamento")
    def pilot_weekly():
        current = current_week()
        week = requested_week(current)
        supervisor = g.account["role"] == "supervisor"
        db = get_db()
        search = request.args.get("q", "").strip()
        filters = selected_filters(request.args)
        page_size = request.args.get("page_size", type=int)
        if page_size not in WEEKLY_PAGE_SIZES:
            page_size = WEEKLY_PAGE_SIZES[0]
        mentors = list_mentors(db, week, current) if supervisor else []
        selected_mentor = request.args.get("mentor", type=int) if supervisor else g.account["id"]
        view_mentors = mentors
        if supervisor and selected_mentor is not None and not any(m["id"] == selected_mentor for m in mentors):
            mentor = db.execute(
                "SELECT id, name, enabled FROM accounts WHERE role='mentor' AND id=?", (selected_mentor,),
            ).fetchone()
            if not mentor:
                abort(404)
            view_mentors = [*mentors, mentor]

        report = []
        team_assignments = list_assignments(db, None, week) if supervisor else []
        mentor_assignments = defaultdict(list)
        for assignment in team_assignments:
            mentor_assignments[assignment["mentor_id"]].append(assignment)
        for mentor in mentors:
            goals, followups = mentor_goals(db, mentor["id"], week)
            interactions = significant_interactions(mentor_assignments[mentor["id"]])
            report.append(dict(mentor=mentor, goals=goals, followups=followups, interactions=interactions))
        team_interactions = significant_interactions(team_assignments)
        selected_interactions = significant_interactions(mentor_assignments[selected_mentor]) if selected_mentor is not None else team_interactions
        selected_report = next((row for row in report if row["mentor"]["id"] == selected_mentor), None)
        totals = [
            dict(day=day, label=label, completed=sum(r["goals"][index]["completed"] for r in report),
                 target=sum(r["goals"][index]["target"] for r in report),
                 students=[dict(student, mentor=row["mentor"]["name"]) for row in report
                           for student in row["goals"][index]["students"]])
            for index, (day, (label, _)) in enumerate(GOALS.items())
        ]

        goals, students, total, page, pages = [], [], 0, 1, 1
        student_count = 0
        if selected_mentor is not None:
            goals = selected_report["goals"] if selected_report else []
            if not goals:
                goals, _ = mentor_goals(db, selected_mentor, week)
            terms = normalize_search(search).split()
            assignments = mentor_assignments[selected_mentor] if supervisor else list_assignments(db, selected_mentor, week)
            student_count = len(assignments)
            rows = [
                row for row in assignments
                if matches_filters(row, filters)
                and all(term in normalize_search(row["full_name"]) for term in terms)
            ]
            students, total, page, pages = paginate(rows, request.args.get("page", type=int), per_page=page_size)

        missing_phones = db.execute("""
            SELECT COUNT(*) AS total
            FROM assignments a JOIN demo_students s ON s.id=a.student_id
            WHERE a.ended_at IS NULL AND (? OR a.mentor_id=?) AND TRIM(s.phone)=''
        """, (selected_mentor is None, selected_mentor)).fetchone()["total"]

        return render_template(
            "pilot/weekly.html", week=week, current=current,
            weekly_return=url_for("pilot_weekly", week=week.isoformat(), mentor=selected_mentor if supervisor else None,
                                  q=search or None, page=page, page_size=page_size, **filters),
            previous_week=week - timedelta(weeks=1) if week.toordinal() > 7 else None,
            next_week=week + timedelta(weeks=1) if week < current else None,
            supervisor=supervisor, selected_mentor=selected_mentor if supervisor else None,
            show_students=selected_mentor is not None, search=search, filter_options=FILTER_OPTIONS, field_tones=FIELD_TONES,
            filters=filters, mentors=view_mentors, goals=goals, report=report, totals=totals,
            team_followups=sum(row["followups"] for row in report),
            selection_name=next((mentor["name"] for mentor in view_mentors if mentor["id"] == selected_mentor), None),
            selection_followups=selected_report["followups"] if selected_report else 0,
            team_interactions=team_interactions, selected_interactions=selected_interactions,
            students=students, student_count=student_count, total=total, page=page, pages=pages,
            page_size=page_size, page_sizes=WEEKLY_PAGE_SIZES,
            notices=list_notices(db, week), kb_links=list_kb_links(db),
            missing_phones=missing_phones, recent_campaigns=list_campaigns(db, selected_mentor, limit=5),
            weekly_coverage=weekly_campaign_coverage(db, selected_mentor, week) if week == current else None,
            outreach_types=OUTREACH_TYPES, response_statuses=RESPONSE_STATUSES,
            follow_up_types=FOLLOW_UP_TYPES, documentation_fields=DOCUMENTATION_FIELDS,
        )

    @app.get("/acompanhamento/metas")
    def pilot_goal_progress():
        if g.account["role"] != "mentor":
            abort(403)
        week = requested_week(current_week())
        goals, _ = mentor_goals(get_db(), g.account["id"], week)
        for goal in goals:
            for student in goal["students"]:
                student["url"] = url_for("student_details", student_id=student["student_id"])
        return jsonify(goals=goals)

    @app.post("/acompanhamento/<int:assignment_id>")
    def pilot_update_weekly(assignment_id):
        if g.account["role"] != "mentor":
            abort(403)
        week = current_week()
        mentor = g.account["id"]
        destination = url_for("pilot_weekly", q=request.form.get("q"), page=request.form.get("page"),
                              page_size=request.form.get("page_size", type=int), **selected_filters(request.form))

        def result(message, status=200):
            if request.accept_mimetypes.best_match(["text/html", "application/json"]) == "application/json":
                return jsonify(message=message), status
            flash(message, "success" if status == 200 else "error")
            return redirect(destination)

        if request.form.get("week") != week.isoformat():
            return result("A semana mudou. Atualize a página para continuar.", 409)
        field = request.form.get("field", "")
        value = request.form.get("value", "")
        if field in DOCUMENTATION_FIELDS and value in ("", "1"):
            value = int(bool(value))
        elif field in EDITABLE_OPTIONS and (value in EDITABLE_OPTIONS[field] or value == ""):
            value = int(value) if field == "follow_up_day" and value else value or None
        else:
            return result("Seleção inválida para o acompanhamento.", 400)

        db = get_db()
        with db.transaction():
            assignment = db.execute("""
                SELECT a.student_id, w.follow_up_day FROM assignments a
                JOIN accounts m ON m.id=a.mentor_id AND m.enabled=1
                LEFT JOIN pilot_weekly_outreach w ON w.assignment_id=a.id AND w.week_start=?
                WHERE a.id=? AND a.mentor_id=? AND a.ended_at IS NULL
            """, (week.isoformat(), assignment_id, mentor)).fetchone()
            if not assignment:
                return result("Atribuição ativa não encontrada.", 404)

            if field == "follow_up_day" and value is not None and assignment["follow_up_day"] != value:
                previous = db.execute("""
                    SELECT 1 FROM assignments a JOIN pilot_weekly_outreach w ON w.assignment_id=a.id
                    WHERE a.id<>? AND a.student_id=? AND a.mentor_id=? AND w.week_start=?
                    AND w.follow_up_day IS NOT NULL
                """, (assignment_id, assignment["student_id"], mentor, week.isoformat())).fetchone()
                if previous:
                    return result("Você já registrou um follow-up para este aluno nesta semana.", 409)
                if value in GOALS:
                    goals, _ = mentor_goals(db, mentor, week)
                    goal = next(item for item in goals if item["day"] == value)
                    if goal["completed"] >= goal["target"]:
                        return result(f"Meta de {goal['label'].lower()} atingida.", 409)

            save_weekly_field(db, assignment_id, week.isoformat(), field, value)
        return result("Salvo.")

    @app.post("/acompanhamento/metas/<int:mentor_id>")
    def pilot_update_goals(mentor_id):
        if g.account["role"] != "supervisor":
            abort(403)
        week = current_week()
        destination = url_for("pilot_weekly", week=week.isoformat(), mentor=mentor_id)
        if request.form.get("week") != week.isoformat():
            flash("A semana mudou. Revise as metas antes de salvar.", "error")
            return redirect(destination)
        proposed = {day: request.form.get(f"target_{day}", type=int) for day in GOALS}
        if any(target is None or target < 0 or target > 10000 for target in proposed.values()):
            flash("Use valores inteiros de 0 a 10.000.", "error")
            return redirect(destination)
        db = get_db()
        with db.transaction():
            if not db.execute(
                "SELECT 1 FROM accounts WHERE id=? AND role='mentor' AND enabled=1", (mentor_id,)
            ).fetchone():
                abort(404)
            goals, _ = mentor_goals(db, mentor_id, week)
            if any(proposed[goal["day"]] < goal["completed"] for goal in goals):
                flash("Uma meta não pode ficar abaixo do total já registrado na semana.", "error")
                return redirect(destination)
            db.executemany("""
                INSERT INTO pilot_goal_targets (mentor_id, effective_week, day, target) VALUES (?, ?, ?, ?)
                ON CONFLICT (mentor_id, effective_week, day) DO UPDATE SET target=excluded.target
            """, [(mentor_id, week.isoformat(), day, value) for day, value in proposed.items()])
        flash("Metas atualizadas para esta semana e as seguintes.", "success")
        return redirect(destination)
