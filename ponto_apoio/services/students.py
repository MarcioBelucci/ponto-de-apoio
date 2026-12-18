"""Regras de negócio e importação de alunos."""

import csv
import io
import json
import re
import unicodedata

from openpyxl import load_workbook

from ponto_apoio.services.campaigns import add_student_to_open_campaigns


def first_name(name):
    """Extrai o primeiro nome de um nome completo."""
    normalized = " ".join((name or "").strip().split())
    return normalized.split(" ")[0] if normalized else ""


def clean_phone(value):
    """Mantém os dígitos de um telefone opcional, sem impor regras por país."""
    value = (value or "").strip()
    if not value:
        return ""
    if not re.fullmatch(r"\+?[0-9 ()-]+", value):
        raise ValueError("Telefone inválido. Use números e os símbolos +, espaços, parênteses ou hífens.")
    digits = re.sub(r"\D", "", value)
    if not digits:
        raise ValueError("Telefone inválido. Informe ao menos um número.")
    return digits


def valid_student_email(value):
    return re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) is not None


def normalize_sheet_phone(value):
    # Planilhas podem exportar números inteiros como texto com sufixo decimal.
    if re.fullmatch(r"[0-9]+\.0+", value):
        return value.split(".", 1)[0]
    return value


def duplicate_student(db, full_name, exclude_id=None):
    """Identifica nomes iguais entre alunos ativos, desconsiderando espaços e caixa."""
    normalized = " ".join(full_name.split()).casefold()
    return next((row for row in list_active_students(db)
                 if row['id'] != exclude_id and ' '.join(row['full_name'].split()).casefold() == normalized), None)


def normalize_search(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value.casefold())
                   if not unicodedata.combining(c))


def list_students(db, search="", archived=False):
    students = db.execute(
        "SELECT * FROM students WHERE active = ? ORDER BY full_name COLLATE NOCASE", (0 if archived else 1,)
    ).fetchall()
    terms = normalize_search(search).split()
    return [student for student in students
            if all(term in normalize_search(student['full_name']) for term in terms)]


def list_active_students(db, search=""):
    return list_students(db, search)


def student_history(db, student_id):
    """Retorna a participação em outreaches e os contatos de metas do aluno."""
    campaigns = db.execute("""
        SELECT c.id, c.title, c.created_at, c.archived_at, se.status, se.sent_at
        FROM sends se JOIN campaigns c ON c.id=se.campaign_id
        WHERE se.student_id=?
        ORDER BY c.created_at DESC, c.id DESC
    """, (student_id,)).fetchall()
    contacts = db.execute("""
        SELECT week_start, CASE WHEN day=1 THEN 0 ELSE day END AS goal_day, MIN(created_at) AS created_at
        FROM weekly_contacts WHERE student_id=?
        GROUP BY week_start, goal_day ORDER BY week_start DESC, goal_day DESC
    """, (student_id,)).fetchall()
    return campaigns, contacts


def add_student(db, full_name, phone="", email="", program="BIU MLP", notes=""):
    """Cria um aluno e o inclui nos outreaches em andamento."""
    normalized_name = " ".join(full_name.strip().split())
    cursor = db.execute(
        """
        INSERT INTO students (full_name, first_name, phone, email, program, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            normalized_name,
            first_name(normalized_name),
            clean_phone(phone),
            email.strip(),
            program.strip() or "BIU MLP",
            notes.strip(),
        ),
    )
    linked_campaigns = add_student_to_open_campaigns(db, cursor.lastrowid)
    return linked_campaigns


def update_student(db, student_id, full_name, phone, email, program, notes):
    """Atualiza as informações editáveis de um aluno ativo."""
    normalized_name = " ".join(full_name.strip().split())
    cursor = db.execute(
        """
        UPDATE students
        SET full_name=?, first_name=?, phone=?, email=?, program=?, notes=?
        WHERE id=? AND active=1
        """,
        (
            normalized_name,
            first_name(normalized_name),
            clean_phone(phone),
            email.strip(),
            program.strip() or "BIU MLP",
            notes.strip(),
            student_id,
        ),
    )
    return cursor.rowcount > 0


def archive_student(db, student_id, archived_at):
    """Arquiva um aluno sem apagar o histórico de envios."""
    return db.execute(
        "UPDATE students SET active=0, archived_at=? WHERE id=? AND active=1",
        (archived_at, student_id),
    ).rowcount > 0


def restore_student(db, student_id):
    """Reativa o aluno e o inclui nos outreaches abertos, sem duplicar registros."""
    cursor = db.execute(
        "UPDATE students SET active=1, archived_at=NULL WHERE id=? AND active=0 AND merged_into IS NULL",
        (student_id,),
    )
    if not cursor.rowcount:
        return None
    return add_student_to_open_campaigns(db, student_id)


def merge_candidates(db, source_id):
    source = db.execute("SELECT * FROM students WHERE id=? AND active=0 AND merged_into IS NULL", (source_id,)).fetchone()
    if not source:
        return None, []
    key = " ".join(source["full_name"].split()).casefold()
    candidates = [row for row in list_active_students(db) if " ".join(row["full_name"].split()).casefold() == key]
    return source, candidates


def merge_students(db, source_id, target_id):
    """Une um arquivado a um ativo, guardando cópia dos registros originais."""
    source, candidates = merge_candidates(db, source_id)
    target = next((row for row in candidates if row["id"] == target_id), None)
    if not target:
        return False
    source_sends = db.execute("SELECT * FROM sends WHERE student_id=?", (source_id,)).fetchall()
    target_sends = db.execute("SELECT * FROM sends WHERE student_id=?", (target_id,)).fetchall()
    source_contacts = db.execute("SELECT * FROM weekly_contacts WHERE student_id=?", (source_id,)).fetchall()
    target_contacts = db.execute("SELECT * FROM weekly_contacts WHERE student_id=?", (target_id,)).fetchall()
    source_weekly_outreach = db.execute(
        "SELECT * FROM weekly_outreach WHERE student_id=?", (source_id,)
    ).fetchall()
    target_weekly_outreach = db.execute(
        "SELECT * FROM weekly_outreach WHERE student_id=?", (target_id,)
    ).fetchall()
    snapshot = dict(source=dict(source), target=dict(target),
                    source_sends=[dict(row) for row in source_sends],
                    target_sends=[dict(row) for row in target_sends],
                    source_contacts=[dict(row) for row in source_contacts],
                    target_contacts=[dict(row) for row in target_contacts],
                    source_weekly_outreach=[dict(row) for row in source_weekly_outreach],
                    target_weekly_outreach=[dict(row) for row in target_weekly_outreach])
    db.execute("INSERT INTO student_merges (source_id, target_id, snapshot) VALUES (?, ?, ?)",
               (source_id, target_id, json.dumps(snapshot, ensure_ascii=False)))
    for send in source_sends:
        other = db.execute("SELECT * FROM sends WHERE campaign_id=? AND student_id=?", (send["campaign_id"], target_id)).fetchone()
        if not other:
            db.execute("UPDATE sends SET student_id=? WHERE id=?", (target_id, send["id"]))
        else:
            status = "sent" if "sent" in (send["status"], other["status"]) else other["status"]
            sent_at = (other["sent_at"] if other["status"] == "sent" else send["sent_at"]) if status == "sent" else (other["sent_at"] or send["sent_at"])
            db.execute("UPDATE sends SET status=?, sent_at=?, opened_at=? WHERE id=?",
                       (status, sent_at, other["opened_at"] or send["opened_at"], other["id"]))
            db.execute("DELETE FROM sends WHERE id=?", (send["id"],))
    for contact in source_contacts:
        other = db.execute("SELECT id FROM weekly_contacts WHERE week_start=? AND day=? AND student_id=?",
                           (contact["week_start"], contact["day"], target_id)).fetchone()
        if other:
            db.execute("DELETE FROM weekly_contacts WHERE id=?", (contact["id"],))
        else:
            db.execute("UPDATE weekly_contacts SET student_id=? WHERE id=?", (target_id, contact["id"]))
    db.execute(
        """
        INSERT INTO weekly_outreach (
            week_start, student_id, outreach_type, response_status, follow_up_day,
            doc_initial, doc_significant, doc_final
        )
        SELECT week_start, ?, outreach_type, response_status, follow_up_day,
               doc_initial, doc_significant, doc_final
        FROM weekly_outreach WHERE student_id=?
        ON CONFLICT (week_start, student_id) DO UPDATE SET
            outreach_type=COALESCE(weekly_outreach.outreach_type, excluded.outreach_type),
            response_status=COALESCE(weekly_outreach.response_status, excluded.response_status),
            follow_up_day=COALESCE(weekly_outreach.follow_up_day, excluded.follow_up_day),
            doc_initial=MAX(weekly_outreach.doc_initial, excluded.doc_initial),
            doc_significant=MAX(weekly_outreach.doc_significant, excluded.doc_significant),
            doc_final=MAX(weekly_outreach.doc_final, excluded.doc_final)
        """,
        (target_id, source_id),
    )
    db.execute("DELETE FROM weekly_outreach WHERE student_id=?", (source_id,))
    db.execute("UPDATE students SET merged_into=? WHERE id=?", (target_id, source_id))
    return True


def read_sheet(upload, csv_separator="auto", include_line_numbers=False, *, max_rows=None, max_columns=None):
    """Lê uma planilha CSV ou XLSX enviada pelo usuário."""
    filename = upload.filename.lower()
    raw = upload.read()
    if filename.endswith(".csv"):
        text = raw.decode("utf-8-sig")
        separators = {"comma": ",", "semicolon": ";", "tab": "\t"}
        def parse(separator):
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True)
            rows, numbers = [], []
            while True:
                line = reader.line_num + 1
                try:
                    row = next(reader)
                except StopIteration:
                    break
                if max_rows is not None and len(rows) >= max_rows:
                    raise ValueError("A planilha excede o limite de linhas da importação.")
                if max_columns is not None and len(row) > max_columns:
                    raise ValueError("A planilha excede o limite de colunas da importação.")
                rows.append(row)
                numbers.append(line)
            return rows, numbers
        if csv_separator not in ("auto", *separators):
            raise ValueError("Selecione um separador CSV válido.")
        try:
            if csv_separator == "auto":
                possible = []
                for separator in separators.values():
                    try:
                        parsed, numbers = parse(separator)
                    except csv.Error:
                        continue
                    if parsed and len(parsed[0]) > 1:
                        possible.append((parsed, numbers))
                if len(possible) > 1:
                    raise ValueError("O separador do CSV é ambíguo. Selecione vírgula, ponto e vírgula ou tabulação.")
                rows, numbers = possible[0] if possible else parse(",")
                if not possible:
                    # Em uma planilha de uma coluna, separadores não citados podem
                    # indicar que o cabeçalho e os dados foram exportados de modos diferentes.
                    for separator in separators.values():
                        try:
                            candidate, _ = parse(separator)
                        except csv.Error:
                            continue
                        if any(len(row) > 1 for row in candidate):
                            raise ValueError("O CSV parece ter separadores inconsistentes. Confira o arquivo ou escolha o separador correto.")
            else:
                rows, numbers = parse(separators[csv_separator])
                if rows and len(rows[0]) == 1:
                    for separator in separators.values():
                        if separator == separators[csv_separator]:
                            continue
                        try:
                            alternative, _ = parse(separator)
                        except csv.Error:
                            continue
                        if alternative and len(alternative[0]) > 1 and all(len(row) <= len(alternative[0]) for row in alternative):
                            raise ValueError("O separador escolhido gerou uma coluna, mas outro separador parece mais adequado. Confira e tente novamente.")
            if rows and any(len(row) > len(rows[0]) for row in rows[1:]):
                raise ValueError("O CSV contém linhas com mais colunas que o cabeçalho. Confira o separador e o conteúdo.")
            return (rows, numbers) if include_line_numbers else rows
        except csv.Error as error:
            raise ValueError("O CSV está malformado. Confira as aspas e o separador do arquivo.") from error
    if filename.endswith(".xlsx"):
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        try:
            sheet = workbook.active
            if sheet is None:
                raise ValueError("A planilha está vazia.")
            if max_rows is not None and sheet.max_row and sheet.max_row > max_rows:
                raise ValueError("A planilha excede o limite de linhas da importação.")
            if max_columns is not None and sheet.max_column and sheet.max_column > max_columns:
                raise ValueError("A planilha excede o limite de colunas da importação.")
            rows = []
            for row in sheet.iter_rows(values_only=True):
                if max_rows is not None and len(rows) >= max_rows:
                    raise ValueError("A planilha excede o limite de linhas da importação.")
                if max_columns is not None and len(row) > max_columns:
                    raise ValueError("A planilha excede o limite de colunas da importação.")
                rows.append(list(row))
        finally:
            workbook.close()
        return (rows, list(range(1, len(rows) + 1))) if include_line_numbers else rows
    raise ValueError("Use um arquivo .xlsx ou .csv.")


def import_students(db, rows, name_index, phone_index=None, email_index=None, errors=None, line_numbers=None,
                    *, contact_updates=None, preview=False):
    """Importa alunos novos e, quando solicitado, preenche contatos em branco."""
    def name_key(value):
        return " ".join(str(value or "").split()).casefold()

    existing = {}
    for student in db.execute("SELECT id, full_name, phone, email FROM students WHERE active=1"):
        existing.setdefault(name_key(student["full_name"]), []).append(student)
    repeated = set()
    if contact_updates is not None:
        seen = set()
        for row in rows:
            if name_index < len(row):
                key = name_key(row[name_index])
                if key in seen:
                    repeated.add(key)
                seen.add(key)
    archived_names = {
        " ".join(row[0].split()).casefold()
        for row in db.execute("SELECT full_name FROM students WHERE active=0")
    }
    added = skipped = 0
    for row_index, row in enumerate(rows):
        if all(value is None or not str(value).strip() for value in row):
            continue
        line_number = line_numbers[row_index] if line_numbers is not None else row_index + 2
        name = str(row[name_index] or "").strip() if name_index < len(row) else ""
        normalized_name = " ".join(name.split())
        if not normalized_name:
            if errors is not None:
                errors.append(f"Linha {line_number}: nome não informado.")
            skipped += 1
            continue
        key = normalized_name.casefold()
        if key in archived_names:
            if errors is not None:
                errors.append(f"Linha {line_number}: nome também encontrado em alunos arquivados; confira antes de reativar ou cadastrar.")
            skipped += 1
            continue
        candidates = existing.get(key)
        if candidates is not None and (contact_updates is None or not candidates):
            if errors is not None:
                errors.append(f"Linha {line_number}: nome já cadastrado entre alunos ativos ou repetido na planilha.")
            skipped += 1
            continue
        if candidates and (len(candidates) != 1 or key in repeated):
            if errors is not None:
                errors.append(f"Linha {line_number}: nome ambíguo entre cadastros ativos ou repetido na planilha; revise antes de atualizar.")
            skipped += 1
            continue
        phone = str(row[phone_index] or "").strip() if phone_index is not None and phone_index < len(row) else ""
        phone = normalize_sheet_phone(phone)
        email = str(row[email_index] or "").strip() if email_index is not None and email_index < len(row) else ""
        if candidates:
            student = candidates[0]
            phone = phone if not (student["phone"] or "").strip() else ""
            email = email if not (student["email"] or "").strip() else ""
        try:
            phone = clean_phone(phone)
        except ValueError:
            if errors is not None:
                errors.append(f"Linha {line_number}: telefone inválido; use números e formatação comum.")
            skipped += 1
            continue
        if email and not valid_student_email(email):
            if errors is not None:
                errors.append(f"Linha {line_number}: e-mail inválido.")
            skipped += 1
            continue
        if candidates:
            if not phone and not email:
                if errors is not None:
                    errors.append(f"Linha {line_number}: cadastro ativo sem contatos em branco que possam ser preenchidos.")
                skipped += 1
                continue
            contact_updates.append([student["id"], student["full_name"], phone, email])
            if not preview:
                db.execute(
                    "UPDATE students SET phone=COALESCE(NULLIF(?, ''), phone), email=COALESCE(NULLIF(?, ''), email) WHERE id=?",
                    (phone, email, student["id"]),
                )
            continue
        if not preview:
            add_student(db, normalized_name, phone=phone, email=email)
        existing[key] = []
        added += 1
    return added, skipped
