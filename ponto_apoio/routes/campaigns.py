"""Rotas de criação, acompanhamento e envio de outreaches."""

from datetime import date, datetime
from urllib.parse import quote

from flask import flash, jsonify, redirect, render_template, request, url_for

from ponto_apoio.database import get_db
from ponto_apoio.pagination import paginate
from ponto_apoio.services.campaigns import (
    CAMPAIGN_AUDIENCES,
    SEND_STATUSES,
    active_student_counts_by_group,
    archive_campaign,
    campaign_by_id,
    create_campaign,
    edit_campaign as update_campaign,
    list_campaign_students,
    list_campaigns,
    restore_campaign,
    set_campaign_status as update_campaign_status,
    set_send_status as update_send_status,
    weekly_campaign_coverage,
    weekly_campaign_sends,
)


from ponto_apoio.services.students import normalize_search
from ponto_apoio.services.weekly_goals import monday
from ponto_apoio.services.weekly_outreach import OUTREACH_TYPES, set_outreach_type


def recipient_page(db, campaign_id, search, status, page, week):
    all_students = list_campaign_students(db, campaign_id)
    terms = normalize_search(search).split()
    if status not in SEND_STATUSES:
        status = "all"
    filtered = [
        student for student in all_students
        if (status == "all" or student["status"] == status)
        and all(term in normalize_search(student["full_name"]) for term in terms)
    ]
    students, filtered_total, page, pages = paginate(filtered, page)
    visible_ids = {student["id"] for student in students}
    other_outreaches = {}
    for send in weekly_campaign_sends(db, week):
        student_id = send["student_id"]
        if student_id in visible_ids and send["campaign_id"] != campaign_id:
            other_outreaches.setdefault(student_id, []).append(send["title"])
    return dict(
        students=students, other_outreaches=other_outreaches, search=search, status=status, page=page, pages=pages,
        total=len(all_students), filtered_total=filtered_total,
        sent_total=sum(student["status"] == "sent" for student in all_students),
        statuses=SEND_STATUSES, quote=quote, outreach_types=OUTREACH_TYPES,
    )


def register_campaign_routes(app):
    """Registra as rotas de outreaches e destinatários."""

    @app.route("/campaigns")
    def campaigns():
        search = request.args.get('q', '').strip()
        status = request.args.get('status', 'all')
        if status not in {'all', 'open', 'closed'}:
            status = 'all'
        archived = request.args.get('view') == 'archived'
        db = get_db()
        campaigns, total, page, pages = paginate(
            list_campaigns(db, status=status, archived=archived, search=search),
            request.args.get('page', 1, type=int))
        return render_template("campaigns.html", campaigns=campaigns, search=search, status=status,
                               archived=archived, total=total, page=page, pages=pages,
                               weekly_coverage=weekly_campaign_coverage(db, monday(date.today())),
                               audiences=CAMPAIGN_AUDIENCES)

    @app.get('/campaigns/<int:campaign_id>/archive-view')
    def archived_campaign_detail(campaign_id):
        db = get_db()
        campaign = campaign_by_id(db, campaign_id, include_archived=True)
        if not campaign or not campaign['archived_at']:
            flash('Outreach arquivado não encontrado.', 'error')
            return redirect(url_for('campaigns', view='archived'))
        return render_template('archived_campaign.html', campaign=campaign, students=list_campaign_students(db, campaign_id),
                               audiences=CAMPAIGN_AUDIENCES)

    @app.post('/campaigns/<int:campaign_id>/restore')
    def restore_campaign_route(campaign_id):
        db = get_db()
        restored = restore_campaign(db, campaign_id)
        db.commit()
        if not restored:
            flash('Outreach arquivado não encontrado.', 'error')
            return redirect(url_for('campaigns', view='archived'))
        flash('Outreach recuperado como encerrado. O histórico foi preservado; você pode reabri-lo quando quiser.', 'success')
        return redirect(url_for('campaign_detail', campaign_id=campaign_id))

    @app.route("/campaigns/new", methods=["GET", "POST"])
    def new_campaign():
        db = get_db()
        title = request.form.get("title", "").strip()
        message_template = request.form.get("message_template", "").strip()
        audience = request.form.get("audience", "all")
        if request.method == "POST":
            if audience not in CAMPAIGN_AUDIENCES:
                flash("Escolha um público válido para o outreach.", "error")
            elif not title or not message_template:
                flash("Informe o título e a mensagem do outreach.", "error")
            else:
                campaign_id = create_campaign(db, title, message_template, audience)
                db.commit()
                flash("Outreach criado.", "success")
                return redirect(url_for("campaign_detail", campaign_id=campaign_id))

        counts = active_student_counts_by_group(db)
        counts["all"] = sum(counts.values())
        return render_template("campaign_form.html", title=title, message_template=message_template,
                               audience=audience, audiences=CAMPAIGN_AUDIENCES, audience_counts=counts)

    @app.route("/campaigns/<int:campaign_id>/edit", methods=["GET", "POST"])
    def edit_campaign(campaign_id):
        db = get_db()
        campaign = campaign_by_id(db, campaign_id)
        if not campaign:
            flash("Outreach não encontrado ou arquivado.", "error")
            return redirect(url_for("campaigns"))

        detail_url = url_for(
            "campaign_detail", campaign_id=campaign_id, q=request.args.get("q"),
            status=request.args.get("status"), page=request.args.get("page", type=int),
        )
        title, message_template = campaign["title"], campaign["message_template"]
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            message_template = request.form.get("message_template", "").strip()
            if not title or not message_template:
                flash("Informe o título e a mensagem do outreach.", "error")
            else:
                updated = update_campaign(db, campaign_id, title, message_template)
                db.commit()
                if not updated:
                    flash("Outreach não encontrado ou arquivado.", "error")
                    return redirect(url_for("campaigns"))
                flash("Outreach atualizado.", "success")
                return redirect(detail_url)

        return render_template(
            "campaign_form.html", editing=True, cancel_url=detail_url,
            title=title, message_template=message_template, campaign=campaign, audiences=CAMPAIGN_AUDIENCES,
        )

    @app.route("/campaigns/<int:campaign_id>")
    def campaign_detail(campaign_id):
        db = get_db()
        campaign = campaign_by_id(db, campaign_id)
        if not campaign:
            flash("Outreach não encontrado.", "error")
            return redirect(url_for("campaigns"))
        week = monday(date.today())
        recipients = recipient_page(db, campaign_id, request.args.get("q", "").strip(),
                                    request.args.get("status", "all"), request.args.get("page", type=int), week)
        return render_template("campaign_detail.html", campaign=campaign, week=week,
                               audiences=CAMPAIGN_AUDIENCES, **recipients)

    @app.post("/campaigns/<int:campaign_id>/students/<int:student_id>/status")
    def set_send_status(campaign_id, student_id):
        search = request.args.get("q", "").strip()
        selected_status = request.args.get("filter_status", "all")
        page = request.args.get("page", 1, type=int) or 1
        destination = url_for("campaign_detail", campaign_id=campaign_id, q=search,
                              status=selected_status, page=page)
        from_student = request.form.get("return_to") == "student"
        if from_student:
            destination = url_for("student_history_page", student_id=student_id,
                                  outreach=campaign_id, _anchor="enviar-outreach")
        wants_json = (not from_student and
                      request.accept_mimetypes.best_match(["text/html", "application/json"]) == "application/json")

        def failure(message, code=400, target=destination):
            if wants_json:
                return jsonify(message=message), code
            flash(message, "error")
            return redirect(target)

        status = request.form.get("status")
        if status not in {"pending", "sent", "skip"} or (from_student and status != "sent"):
            return failure("Situação inválida.")
        timestamp = datetime.now()
        week = monday(timestamp.date())
        outreach_type = request.form.get("outreach_type")
        if (from_student or outreach_type is not None) and (status != "sent" or outreach_type not in OUTREACH_TYPES):
            return failure("Escolha um tipo de outreach válido antes de marcar o envio.")
        submitted_week = request.form.get("week")
        if submitted_week is not None and submitted_week != week.isoformat():
            return failure("A semana mudou. Confira o outreach antes de confirmar o envio.", 409)
        db = get_db()
        changed = update_send_status(
            db, campaign_id, student_id, status, timestamp.isoformat(timespec="seconds"), from_student=from_student,
        )
        if changed and outreach_type is not None:
            set_outreach_type(db, week, student_id, outreach_type)
        if not changed:
            db.rollback()
            target = destination if from_student or campaign_by_id(db, campaign_id) else url_for("campaigns")
            return failure("Destinatário indisponível. Confira se o aluno e o outreach continuam ativos.", 404, target)
        if wants_json:
            campaign = campaign_by_id(db, campaign_id)
            recipients = recipient_page(db, campaign_id, search, selected_status, page, week)
        db.commit()
        if wants_json:
            return jsonify(
                sent_total=recipients["sent_total"], total=recipients["total"],
                filtered_total=recipients["filtered_total"], page=recipients["page"],
                recipient_html=render_template("campaign_recipients.html", campaign=campaign, week=week, **recipients),
            )
        flash("Envio registrado." if from_student else "Situação atualizada.", "success")
        return redirect(destination)

    @app.post("/campaigns/<int:campaign_id>/status")
    def set_campaign_status(campaign_id):
        status = request.form.get("status")
        if status not in {"open", "closed"}:
            flash("Situação inválida.", "error")
            return redirect(url_for("campaign_detail", campaign_id=campaign_id))
        db = get_db()
        changed = update_campaign_status(db, campaign_id, status)
        db.commit()
        if not changed:
            flash("Outreach não encontrado ou arquivado.", "error")
            return redirect(url_for("campaigns"))
        message = "Outreach reaberto. Os alunos ativos do público escolhido foram incluídos." if status == "open" else "Outreach encerrado. O histórico foi preservado e novos alunos não serão incluídos."
        flash(message, "success")
        return redirect(url_for("campaign_detail", campaign_id=campaign_id))

    @app.post("/campaigns/<int:campaign_id>/archive", endpoint="archive_campaign")
    def archive_campaign_route(campaign_id):
        db = get_db()
        changed = archive_campaign(db, campaign_id, datetime.now().isoformat(timespec="seconds"))
        db.commit()
        flash("Outreach arquivado. O histórico foi preservado." if changed else "Outreach não encontrado ou já arquivado.", "success" if changed else "error")
        return redirect(url_for("campaigns"))
