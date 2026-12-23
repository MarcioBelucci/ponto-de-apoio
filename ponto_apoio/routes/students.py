"""Rotas de alunos e importação de planilhas."""

import csv
import io
import json
import secrets
from datetime import date, datetime
from urllib.parse import quote

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for
from openpyxl.utils.exceptions import InvalidFileException
from zipfile import BadZipFile

from ponto_apoio.database import get_db
from ponto_apoio.pagination import paginate
from ponto_apoio.services.campaigns import SEND_STATUSES, STUDENT_GROUPS
from ponto_apoio.services.students import (
    add_student,
    archive_student,
    clean_phone,
    duplicate_student,
    import_students,
    list_active_students,
    list_students,
    merge_candidates,
    merge_students,
    read_sheet,
    restore_student,
    student_history,
    update_student,
    update_student_groups,
)
from ponto_apoio.services.weekly_goals import ACTIVITIES, monday
from ponto_apoio.services.weekly_outreach import OUTREACH_TYPES


def register_student_routes(app):
    """Registra as rotas de gerenciamento de alunos."""

    @app.route("/students")
    def students():
        search = request.args.get("q", "").strip()
        archived = request.args.get("view") == "archived"
        students, total, page, pages = paginate(list_students(get_db(), search, archived), request.args.get('page', 1, type=int))
        return render_template("students.html", students=students, search=search, archived=archived,
                               total=total, page=page, pages=pages, student_groups=STUDENT_GROUPS)

    @app.post("/students/groups")
    def change_student_groups():
        destination = url_for("students", q=request.args.get("q"),
                              page=request.args.get("page", type=int))
        student_group = request.form.get("student_group")
        if student_group == "none":
            student_group = ""
        if student_group not in STUDENT_GROUPS:
            flash("Escolha o grupo que deseja aplicar.", "error")
            return redirect(destination)

        try:
            student_ids = {int(value) for value in request.form.getlist("student_ids")}
        except ValueError:
            flash("Seleção inválida. Selecione os alunos novamente.", "error")
            return redirect(destination)
        if not student_ids:
            flash("Selecione pelo menos um aluno.", "error")
            return redirect(destination)
        if any(not 0 < student_id < 2**63 for student_id in student_ids):
            flash("Seleção inválida. Selecione os alunos novamente.", "error")
            return redirect(destination)

        db = get_db()
        updated = update_student_groups(db, student_ids, student_group)
        db.commit()
        if updated:
            students_label = "aluno" if updated == 1 else "alunos"
            flash(f"Grupo atualizado para {STUDENT_GROUPS[student_group]} em {updated} {students_label}.", "success")
        else:
            flash("Nenhum grupo foi alterado. Confira a seleção e o grupo escolhido.", "error")
        return redirect(destination)

    @app.get("/students/<int:student_id>/history")
    def student_history_page(student_id):
        db = get_db()
        student = db.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
        if not student:
            abort(404)
        campaigns, contacts = student_history(db, student_id)
        drops = db.execute(
            "SELECT week_start, reason FROM student_drops WHERE student_id=? ORDER BY week_start DESC, id DESC",
            (student_id,),
        ).fetchall()
        active_campaigns = [
            campaign for campaign in campaigns
            if campaign["campaign_status"] == "open" and not campaign["archived_at"]
            and (campaign["audience"] == "all" or campaign["audience"] == student["student_group"])
        ] if student["active"] else []
        return render_template(
            "student_history.html", student=student, campaigns=campaigns, active_campaigns=active_campaigns,
            contacts=contacts, activities=ACTIVITIES, drops=drops, statuses=SEND_STATUSES,
            selected_campaign=request.args.get("outreach", type=int), week=monday(date.today()),
            outreach_types=OUTREACH_TYPES, quote=quote, student_groups=STUDENT_GROUPS,
        )

    @app.post("/students", endpoint="add_student")
    def add_student_route():
        full_name = request.form.get("full_name", "").strip()
        if not full_name:
            flash("Informe o nome completo do aluno.", "error")
            return redirect(url_for("students"))

        db = get_db()
        try:
            clean_phone(request.form.get("phone", ""))
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("students"))
        student_group = request.form.get("student_group", "")
        if student_group not in STUDENT_GROUPS:
            flash("Escolha um grupo de aluno válido.", "error")
            return redirect(url_for("students"))
        duplicate = duplicate_student(db, full_name)
        linked = add_student(
            db,
            full_name,
            request.form.get("phone", ""),
            request.form.get("email", ""),
            request.form.get("program", "BYU MLP"),
            request.form.get("notes", ""),
            student_group=student_group,
        )
        db.commit()
        if duplicate:
            flash("Aviso: já existe outro aluno ativo com esse nome. Confira se os cadastros correspondem a pessoas diferentes.", "error")
        suffix = f" Incluído em {linked} outreach(es) em andamento." if linked else ""
        flash(f"Aluno adicionado.{suffix}", "success")
        return redirect(url_for("students"))

    @app.post("/students/<int:student_id>/edit")
    def edit_student(student_id):
        full_name = request.form.get("full_name", "").strip()
        if not full_name:
            flash("O nome não pode ficar vazio.", "error")
            return redirect(url_for("students"))

        db = get_db()
        try:
            clean_phone(request.form.get("phone", ""))
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("students"))
        student_group = request.form.get("student_group")
        if student_group is not None and student_group not in STUDENT_GROUPS:
            flash("Escolha um grupo de aluno válido.", "error")
            return redirect(url_for("students"))
        duplicate = duplicate_student(db, full_name, student_id)
        changed = update_student(
            db, student_id, full_name, request.form.get("phone", ""),
            request.form.get("email", ""), request.form.get("program", "BYU MLP"),
            request.form.get("notes", ""),
            student_group=student_group,
        )
        db.commit()
        if not changed:
            flash("Aluno ativo não encontrado; nenhuma alteração foi salva.", "error")
            return redirect(url_for("students"))
        if duplicate:
            flash("Aviso: já existe outro aluno ativo com esse nome. Confira se os cadastros correspondem a pessoas diferentes.", "error")
        flash("Dados do aluno atualizados.", "success")
        return redirect(url_for("students"))

    @app.post("/students/<int:student_id>/archive", endpoint="archive_student")
    def archive_student_route(student_id):
        db = get_db()
        changed = archive_student(db, student_id, datetime.now().isoformat(timespec="seconds"))
        db.commit()
        flash("Aluno arquivado. O histórico foi preservado." if changed else "Aluno ativo não encontrado ou já arquivado.", "success" if changed else "error")
        return redirect(url_for("students"))

    @app.post("/students/<int:student_id>/restore")
    def restore_student_route(student_id):
        db = get_db()
        student = db.execute("SELECT full_name FROM students WHERE id=? AND active=0 AND merged_into IS NULL", (student_id,)).fetchone()
        if not student:
            flash("Aluno arquivado não encontrado.", "error")
            return redirect(url_for("students", view="archived"))
        duplicate = duplicate_student(db, student["full_name"])
        linked = restore_student(db, student_id)
        db.commit()
        if duplicate:
            flash("Aviso: existe outro aluno ativo com esse nome; confira os cadastros.", "error")
        flash(f"Aluno reativado. Incluído em {linked} outreach(es) em andamento em que ainda não estava.", "success")
        return redirect(url_for("students", view="archived"))

    @app.route("/students/<int:student_id>/merge", methods=["GET", "POST"])
    def merge_student_route(student_id):
        db = get_db()
        source, candidates = merge_candidates(db, student_id)
        if not source:
            flash("Aluno arquivado não encontrado ou já conciliado.", "error")
            return redirect(url_for("students", view="archived"))
        if request.method == "POST":
            target_id = request.form.get("target_id", type=int)
            if request.form.get("confirm") != "yes" or not merge_students(db, student_id, target_id):
                db.rollback()
                flash("Selecione um cadastro ativo de mesmo nome e confirme a conciliação.", "error")
            else:
                db.commit()
                flash("Cadastros conciliados. Os registros originais foram preservados no banco para auditoria.", "success")
                return redirect(url_for("student_history_page", student_id=target_id))
        return render_template("merge_students.html", source=source, candidates=candidates)

    @app.route("/import", methods=["GET", "POST"], endpoint="import_students")
    def import_students_route():
        if request.method == "GET":
            token = session.pop("pending_import", None)
            if token:
                db = get_db()
                db.execute("DELETE FROM pending_imports WHERE token=?", (token,))
                db.commit()
            return render_template("import.html", preview=None)
        upload = request.files.get("file")
        if not upload or not upload.filename:
            flash("Escolha uma planilha para importar.", "error")
            return redirect(url_for("import_students"))
        try:
            rows, line_numbers = read_sheet(upload, request.form.get("csv_separator", "auto"), include_line_numbers=True)
        except UnicodeDecodeError:
            flash("Não foi possível ler o CSV. Salve-o em UTF-8 e tente novamente.", "error")
            return redirect(url_for("import_students"))
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("import_students"))
        except (InvalidFileException, BadZipFile, OSError, KeyError):
            flash("Não foi possível ler a planilha. Verifique o arquivo CSV ou XLSX.", "error")
            return redirect(url_for("import_students"))
        if not rows or not rows[0]:
            flash("A planilha está vazia.", "error")
            return redirect(url_for("import_students"))

        headers = [str(value or f"Coluna {index + 1}").strip() for index, value in enumerate(rows[0])]
        preview = [["" if value is None else str(value) for value in row] for row in rows[1:51]]
        data = [["" if value is None else str(value) for value in row] for row in rows]
        token = secrets.token_urlsafe(32)
        db = get_db()
        db.execute("DELETE FROM pending_imports WHERE created_at < datetime('now', '-1 day')")
        db.execute("DELETE FROM import_reports WHERE created_at < datetime('now', '-1 day')")
        previous = session.get("pending_import")
        if previous:
            db.execute("DELETE FROM pending_imports WHERE token=?", (previous,))
        db.execute("INSERT INTO pending_imports (token, rows_json) VALUES (?, ?)", (token, json.dumps({"rows": data, "line_numbers": line_numbers})))
        db.commit()
        session["pending_import"] = token
        return render_template("import.html", preview=preview, headers=headers)

    @app.post("/import/confirm")
    def confirm_import():
        token = session.get("pending_import")
        db = get_db()
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("SELECT rows_json FROM pending_imports WHERE token=? AND created_at >= datetime('now', '-1 day')", (token,)).fetchone() if token else None
        if not pending:
            db.rollback()
            session.pop("pending_import", None)
            flash("A importação expirou ou já foi concluída. Envie a planilha novamente.", "error")
            return redirect(url_for("import_students"))
        payload = json.loads(pending["rows_json"])
        # Importações iniciadas antes desta atualização podem conter uma lista simples.
        rows = payload["rows"] if isinstance(payload, dict) else payload
        line_numbers = payload.get("line_numbers") if isinstance(payload, dict) else None
        review = payload.get("contact_review") if isinstance(payload, dict) else None
        apply_review = request.form.get("apply_review") == "yes"
        if apply_review and not review:
            db.rollback()
            flash("Confira as atualizações antes de confirmar.", "error")
            return redirect(url_for("import_students"))
        selections = (review["selections"] if apply_review else
                      {field: request.form.get(f"{field}_column", "") for field in ("name", "phone", "email")})
        update_contacts = apply_review or request.form.get("update_contacts") == "yes"
        try:
            indexes = {field: (int(value) if value != "" else None) for field, value in selections.items()}
            chosen = [index for index in indexes.values() if index is not None]
            if indexes["name"] is None or any(index < 0 or index >= len(rows[0]) for index in chosen) or len(chosen) != len(set(chosen)):
                raise ValueError
        except (ValueError, TypeError):
            flash("Escolha a coluna de nomes e use colunas diferentes e válidas para telefone e e-mail.", "error")
            headers = [str(value or f"Coluna {index + 1}") for index, value in enumerate(rows[0])]
            db.rollback()
            return render_template("import.html", preview=rows[1:51], headers=headers,
                                   selections=selections, update_contacts=update_contacts), 400
        import_args = (db, rows[1:], indexes["name"], indexes["phone"], indexes["email"])
        source_lines = line_numbers[1:] if line_numbers is not None else None
        if update_contacts:
            updates, review_errors = [], []
            added, skipped = import_students(*import_args, review_errors, source_lines,
                                             contact_updates=updates, preview=True)
            current_review = {"selections": selections, "updates": updates, "added": added,
                              "skipped": skipped, "errors": review_errors}
            if (not apply_review or request.form.get("review_id") != review.get("id")
                    or any(review.get(key) != value for key, value in current_review.items())):
                if apply_review:
                    flash("Os cadastros mudaram desde a prévia. Confira o resultado atualizado.", "error")
                current_review["id"] = secrets.token_urlsafe(32)
                payload = {"rows": rows, "line_numbers": line_numbers, "contact_review": current_review}
                db.execute("UPDATE pending_imports SET rows_json=? WHERE token=?", (json.dumps(payload), token))
                db.commit()
                return render_template("import_contact_review.html", review=current_review)
        errors = []
        updates = [] if update_contacts else None
        added, skipped = import_students(*import_args, errors, source_lines, contact_updates=updates)
        report_token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO import_reports (token, added, skipped, details_json) VALUES (?, ?, ?, ?)",
                   (report_token, added, skipped,
                    json.dumps({"errors": errors, "updated": len(updates or [])}, ensure_ascii=False)))
        db.execute("DELETE FROM pending_imports WHERE token=?", (token,))
        db.commit()
        session.pop("pending_import", None)
        session["import_report"] = report_token
        return redirect(url_for("import_report"))

    def current_import_report():
        token = session.get("import_report")
        if not token:
            return None
        return get_db().execute(
            "SELECT * FROM import_reports WHERE token=? AND created_at >= datetime('now', '-1 day')", (token,)
        ).fetchone()

    @app.get("/import/report")
    def import_report():
        report = current_import_report()
        if not report:
            flash("O relatório não está disponível ou expirou. Faça uma nova importação.", "error")
            return redirect(url_for("import_students"))
        details = json.loads(report["details_json"])
        response = app.make_response(render_template("import_report.html", report=report,
                                                     details=details["errors"] if isinstance(details, dict) else details,
                                                     updated=details["updated"] if isinstance(details, dict) else 0))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/import/report/download")
    def download_import_report():
        report = current_import_report()
        if not report:
            flash("O relatório não está disponível ou expirou. Faça uma nova importação.", "error")
            return redirect(url_for("import_students"))
        output = io.StringIO(newline="")
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Linha", "Motivo"])
        details = json.loads(report["details_json"])
        for detail in details["errors"] if isinstance(details, dict) else details:
            line, reason = detail.split(": ", 1)
            writer.writerow([line.removeprefix("Linha "), reason])
        response = send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                             as_attachment=True, download_name="linhas-ignoradas.csv")
        response.headers["Cache-Control"] = "no-store"
        return response
