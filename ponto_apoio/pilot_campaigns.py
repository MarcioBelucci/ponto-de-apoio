"""Outreaches por mentor e abertura manual de conversas no WhatsApp."""

from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from flask import abort, flash, g, redirect, render_template, request, url_for

from ponto_apoio.pagination import paginate
from ponto_apoio.pilot_db import utc_timestamp
from ponto_apoio.pilot_weekly import BRASILIA, OUTREACH_TYPES, current_week, save_weekly_field, week_bounds
from ponto_apoio.services.students import first_name, normalize_search


SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_campaigns (
    id INTEGER PRIMARY KEY,
    mentor_id INTEGER NOT NULL REFERENCES accounts(id),
    title TEXT NOT NULL,
    message_template TEXT NOT NULL,
    audience TEXT NOT NULL DEFAULT 'all' CHECK(audience IN ('all', 'pc', 'cd')),
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_at TEXT
);
CREATE TABLE IF NOT EXISTS pilot_campaign_recipients (
    campaign_id INTEGER NOT NULL REFERENCES pilot_campaigns(id),
    assignment_id INTEGER NOT NULL REFERENCES assignments(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','opened','sent','skip')),
    sent_at TEXT,
    PRIMARY KEY (campaign_id, assignment_id)
);
"""

STUDENT_GROUPS = {"": "Sem grupo", "pc": "PC", "cd": "C&D"}
CAMPAIGN_AUDIENCES = {"all": "Todos", "pc": STUDENT_GROUPS["pc"], "cd": STUDENT_GROUPS["cd"]}
CAMPAIGN_STATUSES = {"open": "Em andamento", "closed": "Encerrado"}
SEND_STATUSES = {"pending": "Pendente", "opened": "Aberto", "sent": "Enviado", "skip": "Não enviar"}


def attach_to_open_campaigns(db, assignment_id, mentor_id):
    db.execute("""
        INSERT INTO pilot_campaign_recipients(campaign_id, assignment_id)
        SELECT c.id, a.id FROM assignments a
        JOIN demo_students s ON s.id=a.student_id
        JOIN pilot_campaigns c ON c.mentor_id=a.mentor_id
        WHERE a.id=? AND a.mentor_id=? AND a.ended_at IS NULL
          AND c.status='open' AND c.archived_at IS NULL
          AND (c.audience='all' OR c.audience=s.student_group)
        ON CONFLICT (campaign_id, assignment_id) DO NOTHING
    """, (assignment_id, mentor_id))


def include_active_portfolio(db, campaign_id, mentor_id):
    db.execute("""
        INSERT INTO pilot_campaign_recipients(campaign_id, assignment_id)
        SELECT c.id, a.id FROM pilot_campaigns c
        JOIN assignments a ON a.mentor_id=c.mentor_id AND a.ended_at IS NULL
        JOIN demo_students s ON s.id=a.student_id
        WHERE c.id=? AND c.mentor_id=? AND c.status='open' AND c.archived_at IS NULL
          AND (c.audience='all' OR c.audience=s.student_group)
        ON CONFLICT (campaign_id, assignment_id) DO NOTHING
    """, (campaign_id, mentor_id))


def remove_pending_outside_audience(db, *, campaign_id=None, assignment_id=None):
    """Atualiza só as pendências sem envio de atribuições ativas."""
    db.execute("""
        DELETE FROM pilot_campaign_recipients
        WHERE status='pending' AND sent_at IS NULL
          AND campaign_id=COALESCE(?, campaign_id)
          AND assignment_id=COALESCE(?, assignment_id)
          AND EXISTS (
              SELECT 1 FROM pilot_campaigns c
              JOIN assignments a ON a.id=pilot_campaign_recipients.assignment_id AND a.mentor_id=c.mentor_id
              JOIN demo_students s ON s.id=a.student_id
              WHERE c.id=pilot_campaign_recipients.campaign_id AND c.status='open' AND c.archived_at IS NULL
                AND a.ended_at IS NULL AND c.audience<>'all' AND c.audience<>s.student_group
          )
    """, (campaign_id, assignment_id))


def active_audience_counts(db, mentor_id):
    counts = dict.fromkeys(STUDENT_GROUPS, 0)
    for row in db.execute("""
        SELECT s.student_group, COUNT(*) AS total
        FROM assignments a JOIN demo_students s ON s.id=a.student_id
        WHERE a.mentor_id=? AND a.ended_at IS NULL
        GROUP BY s.student_group
    """, (mentor_id,)):
        counts[row["student_group"]] = row["total"]
    counts["all"] = sum(counts.values())
    return counts


def campaign_for(db, campaign_id, owner_required=False):
    account = g.account
    supervisor = account["role"] == "supervisor"
    if owner_required and supervisor:
        abort(403)
    campaign = db.execute("""
        SELECT c.*, m.name AS mentor FROM pilot_campaigns c
        JOIN accounts m ON m.id=c.mentor_id
        WHERE c.id=? AND (? OR c.mentor_id=?) AND (? OR m.enabled=1)
    """, (campaign_id, supervisor, account["id"], supervisor)).fetchone()
    if not campaign:
        abort(404)
    return campaign


def assignment_campaign_history(db, assignments):
    """Lista campanhas das atribuições já autorizadas na ficha do aluno."""
    assignment_ids = tuple(assignment["id"] for assignment in assignments)
    placeholders = ", ".join("?" for _ in assignment_ids)
    rows = db.execute(f"""
        SELECT c.id AS campaign_id, c.title, c.archived_at, m.name AS mentor, r.status, r.sent_at, a.ended_at,
               a.id AS assignment_id, c.message_template, s.name, s.phone,
               CASE WHEN c.status='open' AND c.archived_at IS NULL AND a.ended_at IS NULL
                     AND (c.audience='all' OR c.audience=s.student_group) THEN 1 ELSE 0 END AS editable
        FROM pilot_campaign_recipients r
        JOIN assignments a ON a.id=r.assignment_id
        JOIN pilot_campaigns c ON c.id=r.campaign_id AND c.mentor_id=a.mentor_id
        JOIN accounts m ON m.id=a.mentor_id
        JOIN demo_students s ON s.id=a.student_id
        WHERE r.assignment_id IN ({placeholders})
        ORDER BY c.created_at DESC, c.id DESC, a.id DESC
    """, assignment_ids)
    history = []
    for row in rows:
        entry = dict(row)
        entry['message'] = entry['message_template'].replace('{nome}', first_name(entry['name']))
        entry['query'] = urlencode({'phone': entry['phone'], 'text': entry['message']}, quote_via=quote) if entry['phone'] else ''
        if entry["sent_at"]:
            entry["sent_at"] = datetime.fromisoformat(entry["sent_at"]).replace(tzinfo=timezone.utc).astimezone(BRASILIA)
        history.append(entry)
    return history


def list_campaigns(db, mentor_id, *, archived=False, status="", limit=None):
    sql = """
        SELECT c.id, c.title, c.status, c.audience, m.name AS mentor, COUNT(r.assignment_id) AS total,
               SUM(CASE WHEN r.status='sent' THEN 1 ELSE 0 END) AS sent
        FROM pilot_campaigns c JOIN accounts m ON m.id=c.mentor_id
        LEFT JOIN pilot_campaign_recipients r ON r.campaign_id=c.id
        WHERE (? OR c.mentor_id=?) AND (c.archived_at IS NOT NULL)=?
          AND (?='' OR c.status=?)
        GROUP BY c.id, c.title, c.status, c.audience, m.name
        ORDER BY c.id DESC
    """
    params = (mentor_id is None, mentor_id, archived, status, status)
    if limit is not None:
        sql += " LIMIT ?"
        params += (limit,)
    return db.execute(sql, params).fetchall()


def weekly_campaign_coverage(db, mentor_id, week):
    start, end = week_bounds(week)
    counts = db.execute("""
        SELECT s.student_group, COUNT(*) AS total,
               SUM(CASE WHEN EXISTS (
                   SELECT 1 FROM pilot_campaign_recipients r
                   JOIN assignments delivered ON delivered.id=r.assignment_id
                   WHERE delivered.student_id=a.student_id AND (? OR delivered.id=a.id)
                     AND r.status='sent' AND r.sent_at>=? AND r.sent_at<?
               ) THEN 1 ELSE 0 END) AS reached
        FROM assignments a JOIN demo_students s ON s.id=a.student_id
        JOIN accounts m ON m.id=a.mentor_id AND m.enabled=1
        WHERE a.ended_at IS NULL AND (? OR a.mentor_id=?)
        GROUP BY s.student_group
    """, (mentor_id is None, start, end, mentor_id is None, mentor_id)).fetchall()
    by_group = {row['student_group']: dict(row) for row in counts}
    groups = [dict(label=label, total=by_group.get(code, {}).get('total', 0),
                   reached=by_group.get(code, {}).get('reached', 0))
              for code, label in STUDENT_GROUPS.items() if code or code in by_group]
    return dict(week=week, groups=groups, total=sum(group['total'] for group in groups),
                reached=sum(group['reached'] for group in groups))


def register_pilot_campaigns(app, get_db):
    @app.get("/outreaches")
    def pilot_campaigns():
        search = request.args.get("q", "").strip()
        status = request.args.get("status", "")
        if status not in CAMPAIGN_STATUSES:
            status = ""
        archived = request.args.get("view") == "archived"
        mentor_id = None if g.account["role"] == "supervisor" else g.account["id"]
        db = get_db()
        campaigns = list_campaigns(db, mentor_id, archived=archived, status=status)
        terms = normalize_search(search).split()
        filtered = [
            campaign for campaign in campaigns
            if all(term in normalize_search(campaign["title"]) for term in terms)
        ]
        rows, _, page, pages = paginate(filtered, request.args.get("page", type=int))
        return render_template(
            "pilot/campaigns.html", campaigns=rows, page=page, pages=pages,
            search=search, status=status, archived=archived, campaign_statuses=CAMPAIGN_STATUSES,
            audiences=CAMPAIGN_AUDIENCES, weekly_coverage=weekly_campaign_coverage(db, mentor_id, current_week()),
        )

    @app.route("/outreaches/novo", methods=["GET", "POST"])
    @app.route("/outreaches/<int:campaign_id>/editar", methods=["GET", "POST"])
    def pilot_new_campaign(campaign_id=None):
        if g.account["role"] != "mentor":
            abort(403)
        db = get_db()
        mentor_id = g.account["id"]
        campaign = campaign_for(db, campaign_id, owner_required=True) if campaign_id is not None else None
        if campaign and campaign["archived_at"]:
            abort(409)
        values = dict(campaign) if request.method == "GET" and campaign else request.form
        title = " ".join(values.get("title", "").split())
        message = values.get("message_template", "").strip()
        audience = values.get("audience", "all")

        def form():
            return render_template(
                "pilot/campaign_form.html", title=title, message_template=message, audience=audience,
                audiences=CAMPAIGN_AUDIENCES, audience_counts=active_audience_counts(db, mentor_id),
                campaign=campaign,
            )

        if request.method == "GET":
            return form()
        if audience not in CAMPAIGN_AUDIENCES:
            flash("Escolha um público válido para o outreach.", "error")
            return form(), 400
        if not title or len(title) > 120 or not message or len(message) > 3000:
            flash("Informe um título de até 120 caracteres e uma mensagem de até 3.000 caracteres.", "error")
            return form(), 400
        with db.transaction():
            if not db.execute("SELECT 1 FROM accounts WHERE id=? AND enabled=1", (mentor_id,)).fetchone():
                abort(403)
            if campaign:
                campaign = campaign_for(db, campaign_id, owner_required=True)
                if campaign["archived_at"]:
                    abort(409)
                db.execute("""
                    UPDATE pilot_campaigns SET title=?, message_template=?, audience=? WHERE id=?
                """, (title, message, audience, campaign_id))
                remove_pending_outside_audience(db, campaign_id=campaign_id)
            else:
                campaign_id = db.execute("""
                    INSERT INTO pilot_campaigns(mentor_id, title, message_template, audience) VALUES (?, ?, ?, ?) RETURNING id
                """, (mentor_id, title, message, audience)).fetchone()["id"]
            include_active_portfolio(db, campaign_id, mentor_id)
        flash("Outreach atualizado." if campaign else "Outreach criado.", "success")
        return redirect(url_for("pilot_campaign_detail", campaign_id=campaign_id))

    @app.get("/outreaches/<int:campaign_id>")
    def pilot_campaign_detail(campaign_id):
        db = get_db()
        campaign = campaign_for(db, campaign_id)
        editable = g.account["role"] == "mentor" and not campaign["archived_at"] and campaign["status"] == "open"
        recipients = db.execute("""
            SELECT a.id AS assignment_id, a.student_id, a.ended_at, s.name, r.status, r.sent_at,
                   (c.audience='all' OR c.audience=s.student_group) AS eligible,
                   CASE WHEN ? AND a.ended_at IS NULL AND (c.audience='all' OR c.audience=s.student_group)
                        THEN s.phone ELSE '' END AS phone
            FROM pilot_campaign_recipients r
            JOIN assignments a ON a.id=r.assignment_id
            JOIN pilot_campaigns c ON c.id=r.campaign_id AND c.mentor_id=a.mentor_id
            JOIN demo_students s ON s.id=a.student_id
            WHERE r.campaign_id=? AND a.mentor_id=?
            ORDER BY LOWER(s.name), a.id
        """, (editable, campaign_id, campaign["mentor_id"])).fetchall()
        search = request.args.get("q", "").strip()
        status = request.args.get("status", "")
        terms = normalize_search(search).split()
        filtered = [
            recipient for recipient in recipients
            if (status not in SEND_STATUSES or status == recipient["status"])
            and all(term in normalize_search(recipient["name"]) for term in terms)
        ]
        selected, total, page, pages = paginate(filtered, request.args.get("page", type=int))
        week = current_week()
        start, end = week_bounds(week)
        other_outreaches = {}
        for send in db.execute("""
            SELECT r.assignment_id, c.title FROM pilot_campaign_recipients r
            JOIN pilot_campaigns c ON c.id=r.campaign_id
            WHERE c.mentor_id=? AND c.id<>? AND r.status='sent' AND r.sent_at>=? AND r.sent_at<?
            ORDER BY r.sent_at DESC, c.id DESC
        """, (campaign["mentor_id"], campaign_id, start, end)):
            other_outreaches.setdefault(send["assignment_id"], []).append(send["title"])
        rows = []
        for recipient in selected:
            row = dict(recipient)
            row["other_outreaches"] = other_outreaches.get(row["assignment_id"], [])
            row["message"] = campaign["message_template"].replace("{nome}", first_name(row["name"]))
            row["query"] = urlencode({"phone": row["phone"], "text": row["message"]}, quote_via=quote) if row["phone"] else ""
            rows.append(row)
        return render_template(
            "pilot/campaign_detail.html", campaign=campaign, editable=editable, rows=rows,
            search=search, status=status, page=page, pages=pages, total=total, statuses=SEND_STATUSES,
            campaign_statuses=CAMPAIGN_STATUSES, audiences=CAMPAIGN_AUDIENCES, outreach_types=OUTREACH_TYPES, week=week.isoformat(),
            sent=sum(row["status"] == "sent" for row in recipients), recipient_count=len(recipients),
        )

    @app.post("/outreaches/<int:campaign_id>/situacao")
    def pilot_campaign_status(campaign_id):
        db = get_db()
        status = request.form.get("status")
        if status not in CAMPAIGN_STATUSES:
            abort(400)
        with db.transaction():
            campaign = campaign_for(db, campaign_id, owner_required=True)
            if campaign["archived_at"]:
                abort(409)
            db.execute("UPDATE pilot_campaigns SET status=? WHERE id=?", (status, campaign_id))
            if status == "open":
                remove_pending_outside_audience(db, campaign_id=campaign_id)
                include_active_portfolio(db, campaign_id, campaign["mentor_id"])
        flash("Outreach reaberto." if status == "open" else "Outreach encerrado.", "success")
        return redirect(url_for("pilot_campaign_detail", campaign_id=campaign_id))

    @app.post("/outreaches/<int:campaign_id>/arquivar")
    def pilot_archive_campaign(campaign_id):
        db = get_db()
        with db.transaction():
            campaign_for(db, campaign_id, owner_required=True)
            changed = db.execute("""
                UPDATE pilot_campaigns SET archived_at=? WHERE id=? AND archived_at IS NULL
            """, (utc_timestamp(), campaign_id)).rowcount
            if not changed:
                abort(409)
        flash("Outreach arquivado. O histórico foi preservado.", "success")
        return redirect(url_for("pilot_campaigns", view="archived"))

    @app.post("/outreaches/<int:campaign_id>/recuperar")
    def pilot_restore_campaign(campaign_id):
        db = get_db()
        with db.transaction():
            campaign_for(db, campaign_id, owner_required=True)
            changed = db.execute("""
                UPDATE pilot_campaigns SET archived_at=NULL, status='closed'
                WHERE id=? AND archived_at IS NOT NULL
            """, (campaign_id,)).rowcount
            if not changed:
                abort(409)
        flash("Outreach recuperado como encerrado.", "success")
        return redirect(url_for("pilot_campaign_detail", campaign_id=campaign_id))

    @app.post("/outreaches/<int:campaign_id>/destinatarios/<int:assignment_id>")
    def pilot_campaign_send_status(campaign_id, assignment_id):
        db = get_db()
        destination = url_for(
            "pilot_campaign_detail", campaign_id=campaign_id, q=request.args.get("q"),
            status=request.args.get("status"), page=request.args.get("page", type=int),
        )
        status = request.form.get("send_status")
        outreach_type = request.form.get("outreach_type")
        if status not in SEND_STATUSES or (status == "sent" and outreach_type not in OUTREACH_TYPES):
            abort(400)
        with db.transaction():
            campaign = campaign_for(db, campaign_id, owner_required=True)
            if campaign["archived_at"] or campaign["status"] != "open":
                abort(409)
            recipient = db.execute("""
                SELECT r.status, a.student_id FROM pilot_campaign_recipients r
                JOIN assignments a ON a.id=r.assignment_id AND a.ended_at IS NULL
                JOIN pilot_campaigns c ON c.id=r.campaign_id AND c.mentor_id=a.mentor_id
                JOIN demo_students s ON s.id=a.student_id
                WHERE r.campaign_id=? AND r.assignment_id=? AND a.mentor_id=?
                  AND (c.audience='all' OR c.audience=s.student_group)
            """, (campaign_id, assignment_id, campaign["mentor_id"])).fetchone()
            if not recipient:
                abort(404)
            if request.form.get('from_student') == '1':
                destination = url_for('student_details', student_id=recipient['student_id'])
            if status == "sent":
                week = current_week().isoformat()
                if request.form.get("week") != week:
                    flash("A semana mudou. Confira o outreach antes de confirmar o envio.", "error")
                    return redirect(destination)
                save_weekly_field(db, assignment_id, week, "outreach_type", outreach_type)
            db.execute("""
                UPDATE pilot_campaign_recipients
                SET status=?, sent_at=CASE WHEN ?='sent' AND (status<>'sent' OR sent_at IS NULL) THEN ? ELSE sent_at END
                WHERE campaign_id=? AND assignment_id=?
            """, (status, status, utc_timestamp(), campaign_id, assignment_id))
        flash("Situação atualizada.", "success")
        return redirect(destination)
