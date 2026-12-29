"""Importação de alunos e suas atribuições no piloto."""

import csv
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import io
import json
import secrets
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from flask import abort, flash, g, redirect, render_template, request, send_file, session, url_for
from openpyxl.utils.exceptions import InvalidFileException

from ponto_apoio.pilot_db import utc_timestamp
from ponto_apoio.pilot_campaigns import STUDENT_GROUPS
from ponto_apoio.pilot_students import active_mentors, insert_student, student_name_key, student_profile
from ponto_apoio.services.students import normalize_search, normalize_sheet_phone, read_sheet


SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_imports (
    token TEXT PRIMARY KEY,
    supervisor_id INTEGER NOT NULL REFERENCES accounts(id),
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0
);
"""

COLUMNS = {"name": "Nome", "phone": "Telefone", "email": "E-mail", "country": "País", "program": "Programa"}
TEAM_COLUMNS = {"name": "Nome do aluno", "mentor": "Mentor", "country": "País"}
SINGLE_COLUMNS = {"name": "Nome do aluno", "country": "País"}


def expired_before():
    return (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")


def read_upload(upload, separator):
    if upload.filename.lower().endswith(".xlsx"):
        with ZipFile(upload.stream) as archive:
            if sum(item.file_size for item in archive.infolist()) > 16 * 1024 * 1024:
                raise ValueError("O arquivo Excel tem mais dados do que o limite de importação.")
        upload.stream.seek(0)
    rows, lines = read_sheet(upload, separator, include_line_numbers=True, max_rows=2001, max_columns=64)
    if not rows or not rows[0] or not any(value is not None and str(value).strip() for value in rows[0]):
        raise ValueError("Inclua uma linha de cabeçalho na planilha.")
    return {"rows": [["" if cell is None else str(cell) for cell in row] for row in rows], "lines": lines}


def selections(form, columns, *, team=False, single=False):
    fields = TEAM_COLUMNS if team else SINGLE_COLUMNS if single else COLUMNS
    indexes = {field: int(form[f"{field}_column"]) if form.get(f"{field}_column") else None for field in fields}
    chosen = [index for index in indexes.values() if index is not None]
    if (indexes["name"] is None or (team and len(chosen) != len(fields))
            or any(not 0 <= index < columns for index in chosen) or len(set(chosen)) != len(chosen)):
        raise ValueError("Selecione colunas diferentes para nome do aluno, mentor e país." if team else
                         "Use uma coluna de nome e colunas diferentes para os demais campos.")
    return indexes


def cell(row, index):
    return row[index] if index is not None and index < len(row) else ""


def mentor_key(name):
    return " ".join(normalize_search(name).split())


def sheet_mentors(batch, mentor_index, mentors):
    names = {}
    counts = Counter()
    for row in batch["rows"][1:]:
        name = cell(row, mentor_index).strip()
        key = mentor_key(name)
        if key:
            names.setdefault(key, name)
            counts[key] += 1
    matches = defaultdict(list)
    for mentor in mentors:
        matches[mentor_key(mentor["name"])].append(mentor["id"])
    return [
        dict(key=key, name=name, count=counts[key],
             suggested=matches[key][0] if len(matches[key]) == 1 else None)
        for key, name in names.items()
    ]


def build_import_plan(db, batch, indexes, mentor_id, update_contacts, *, mentor_mapping=None):
    students_by_name = {}
    for row in db.execute("""
        SELECT s.id, s.name, s.phone, s.email, a.mentor_id
        FROM demo_students s LEFT JOIN assignments a ON a.student_id=s.id AND a.ended_at IS NULL
    """):
        students_by_name.setdefault(student_name_key(row["name"]), []).append(row)

    planned, updates, issues = [], [], []
    seen = set()
    rows = batch["rows"][1:]
    name_index = indexes["name"]
    repetitions = Counter(student_name_key(cell(row, name_index)) for row in rows)

    for row, line in zip(rows, batch["lines"][1:]):
        if not any(value.strip() for value in row):
            continue
        fields = {key: cell(row, index) for key, index in indexes.items()}
        target_mentor = mentor_id
        if mentor_mapping is not None:
            target_mentor = mentor_mapping.get(mentor_key(fields["mentor"]))
            if target_mentor is None:
                issues.append([line, "A linha não tem um mentor vinculado."])
                continue
        key = student_name_key(fields["name"])
        candidates = students_by_name.get(key, [])
        if any(student["mentor_id"] is None for student in candidates):
            issues.append([line, "Nome encontrado em cadastro arquivado ou conciliado."])
            continue
        if (key in seen or (mentor_mapping is not None and key and repetitions[key] > 1)
                or (candidates and (len(candidates) != 1 or repetitions[key] > 1))):
            issues.append([line, "Nome repetido na planilha ou ambíguo entre cadastros existentes."])
            continue
        fields["phone"] = normalize_sheet_phone(fields.get("phone", "").strip())
        if candidates:
            student = candidates[0]
            if not update_contacts or student["mentor_id"] != target_mentor:
                issues.append([line, "Nome já cadastrado. A atribuição existente foi preservada."])
                continue
            if student["phone"]:
                fields["phone"] = ""
            if student["email"]:
                fields["email"] = ""
        try:
            profile = student_profile(fields)
        except ValueError as error:
            issues.append([line, str(error)])
            continue

        if candidates:
            if not (profile["phone"] or profile["email"]):
                issues.append([line, "Cadastro sem contatos em branco que possam ser preenchidos."])
                continue
            updates.append(dict(id=student["id"], name=student["name"], phone=profile["phone"], email=profile["email"]))
        else:
            planned.append(dict(profile, mentor_id=target_mentor, line=line))
        seen.add(key)
    return {"planned": planned, "updates": updates, "issues": issues}


def register_pilot_import(app, get_db):
    def import_context():
        if g.account["role"] != "supervisor":
            abort(403)
        return get_db(), g.account["id"]

    def batch_for(db, supervisor, completed):
        token = session.get("pilot_import")
        if not token:
            return None
        row = db.execute("""
            SELECT payload FROM pilot_imports
            WHERE token=? AND supervisor_id=? AND completed=? AND created_at>=?
        """, (token, supervisor, completed, expired_before())).fetchone()
        return json.loads(row["payload"]) if row else None

    def expired():
        flash("A importação expirou ou já foi concluída. Envie a planilha novamente.", "error")
        return redirect(url_for("pilot_import_students"))

    @app.route("/importar", methods=["GET", "POST"])
    def pilot_import_students():
        db, supervisor = import_context()
        mentors = active_mentors(db)
        if request.method == "GET":
            return render_template("pilot/import.html", mentors=mentors)
        upload = request.files.get("file")
        if not upload or not upload.filename:
            flash("Escolha uma planilha.", "error")
            return redirect(url_for("pilot_import_students"))
        try:
            batch = read_upload(upload, request.form.get("csv_separator", "auto"))
        except UnicodeDecodeError:
            flash("Salve o CSV em UTF-8 e tente novamente.", "error")
            return redirect(url_for("pilot_import_students"))
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("pilot_import_students"))
        except (InvalidFileException, BadZipFile, OSError, KeyError, ParseError):
            flash("Não foi possível ler a planilha CSV ou XLSX.", "error")
            return redirect(url_for("pilot_import_students"))

        mode = request.form.get("import_mode")
        batch["team"] = mode == "team"
        batch["single"] = mode == "single"
        token = secrets.token_urlsafe(32)
        with db.transaction():
            db.execute("DELETE FROM pilot_imports WHERE created_at<?", (expired_before(),))
            db.execute("DELETE FROM pilot_imports WHERE token=? AND supervisor_id=?", (session.get("pilot_import"), supervisor))
            db.execute("INSERT INTO pilot_imports(token, supervisor_id, created_at, payload) VALUES (?, ?, ?, ?)",
                       (token, supervisor, utc_timestamp(), json.dumps(batch)))
        session["pilot_import"] = token
        return render_template("pilot/import.html", mentors=mentors, batch=batch,
                               columns=TEAM_COLUMNS if batch["team"] else SINGLE_COLUMNS if batch["single"] else COLUMNS,
                               token=token)

    def render_review(review, status=200, groups=None):
        return render_template("pilot/import_review.html", review=review, student_groups=STUDENT_GROUPS,
                               groups=groups or {}), status

    @app.post("/importar/revisar")
    def pilot_review_import():
        db, supervisor = import_context()
        mentor = request.form.get("mentor", type=int)
        token = session.get("pilot_import")
        if not token or request.form.get("batch_token") != token:
            return expired()
        with db.transaction():
            batch = batch_for(db, supervisor, 0)
            if not batch:
                return expired()
            team = batch.get("team", False)
            single = batch.get("single", False)
            columns = TEAM_COLUMNS if team else SINGLE_COLUMNS if single else COLUMNS
            mentors = active_mentors(db)
            mentor_labels = {str(account["id"]): account["name"] for account in mentors}
            mapping = None
            try:
                indexes = selections(request.form, len(batch["rows"][0]), team=team, single=single)
                if team:
                    names = sheet_mentors(batch, indexes["mentor"], mentors)
                    if request.form.get("resolve_mentors") != "yes":
                        return render_template("pilot/import_mentors.html", names=names, mentors=mentors,
                                               indexes=indexes, token=token)
                    mapping = {}
                    for index, entry in enumerate(names):
                        choice = request.form.get(f"mentor_{index}")
                        if choice == "skip":
                            continue
                        if choice not in mentor_labels:
                            raise ValueError("Vincule cada nome da planilha a um mentor ativo ou escolha ignorar suas linhas.")
                        mapping[entry["key"]] = int(choice)
                elif str(mentor) not in mentor_labels:
                    raise ValueError("Selecione um mentor ativo para receber os alunos.")
            except ValueError as error:
                flash(str(error), "error")
                return render_template("pilot/import.html", mentors=mentors, batch=batch,
                                       columns=columns, token=token, selected=request.form), 400
            update_contacts = not (team or single) and request.form.get("update_contacts") == "yes"
            plan = build_import_plan(db, batch, indexes, mentor, update_contacts, mentor_mapping=mapping)
            batch["review"] = dict(mentor=mentor, mentor_label=mentor_labels.get(str(mentor)),
                                   mentor_labels=mentor_labels, mentor_mapping=mapping, team=team, single=single,
                                   indexes=indexes, update_contacts=update_contacts, plan=plan,
                                   revision=secrets.token_urlsafe(24))
            db.execute("UPDATE pilot_imports SET payload=? WHERE token=?", (json.dumps(batch), session["pilot_import"]))
        return render_review(batch["review"])

    @app.post("/importar/confirmar")
    def pilot_confirm_import():
        db, supervisor = import_context()
        with db.transaction():
            batch = batch_for(db, supervisor, 0)
            if not batch or "review" not in batch:
                return expired()
            review = batch["review"]
            if request.form.get("revision") != review["revision"]:
                flash("Confira a prévia mais recente antes de confirmar.", "error")
                return render_review(review, 409)
            mentor = review["mentor"]
            mapping = review.get("mentor_mapping")
            target_ids = set(mapping.values()) if mapping is not None else {mentor}
            if not target_ids.issubset({account["id"] for account in active_mentors(db)}):
                flash("Um mentor selecionado foi desativado. Envie a planilha e reveja as atribuições.", "error")
                return redirect(url_for("pilot_import_students"))
            plan = build_import_plan(db, batch, review["indexes"], mentor, review["update_contacts"], mentor_mapping=mapping)
            groups = {profile["line"]: request.form.get(f'group_{profile["line"]}', "")
                      for profile in plan["planned"]} if review.get("team") or review.get("single") else {}
            if plan != review["plan"]:
                review.update(plan=plan, revision=secrets.token_urlsafe(24))
                db.execute("UPDATE pilot_imports SET payload=? WHERE token=?", (json.dumps(batch), session["pilot_import"]))
                flash("Os cadastros mudaram. Confira a prévia atualizada.", "error")
                return render_review(review, 409, groups)

            if any(group not in STUDENT_GROUPS for group in groups.values()):
                flash("Escolha um grupo válido para cada aluno.", "error")
                return render_review(review, 400, groups)
            for profile in plan["planned"]:
                insert_student(db, profile, profile["mentor_id"], student_group=groups.get(profile["line"], ""))
            for update in plan["updates"]:
                db.execute("""
                    UPDATE demo_students SET phone=COALESCE(NULLIF(?, ''), phone),
                        email=COALESCE(NULLIF(?, ''), email) WHERE id=?
                """, (update["phone"], update["email"], update["id"]))
            report = dict(added=len(plan["planned"]), updated=len(plan["updates"]), issues=plan["issues"])
            db.execute("UPDATE pilot_imports SET payload=?, completed=1 WHERE token=?",
                       (json.dumps(report), session["pilot_import"]))
        return redirect(url_for("pilot_import_report"))

    @app.get("/importar/resultado")
    def pilot_import_report():
        db, supervisor = import_context()
        report = batch_for(db, supervisor, 1)
        if report is None:
            return expired()
        return render_template("pilot/import_report.html", report=report)

    @app.get("/importar/resultado.csv")
    def pilot_import_csv():
        db, supervisor = import_context()
        report = batch_for(db, supervisor, 1)
        if report is None:
            return expired()
        output = io.StringIO(newline="")
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Linha", "Motivo"])
        writer.writerows(report["issues"])
        return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                         as_attachment=True, download_name="linhas-ignoradas.csv")
