"""Regras de negócio para outreaches e envios."""

from datetime import timedelta


SEND_STATUSES = {"pending": "Pendente", "opened": "Aberto", "sent": "Enviado", "skip": "Não enviar"}


def campaign_by_id(db, campaign_id, include_archived=False):
    return db.execute(
        "SELECT * FROM campaigns WHERE id = ? AND (archived_at IS NULL OR ? = 1)", (campaign_id, include_archived)
    ).fetchone()


def add_student_to_open_campaigns(db, student_id):
    """Inclui um aluno em todos os outreaches abertos, sem duplicar envios."""
    cursor = db.execute(
        """
        INSERT OR IGNORE INTO sends (campaign_id, student_id)
        SELECT id, ? FROM campaigns
        WHERE status = 'open' AND archived_at IS NULL
        """,
        (student_id,),
    )
    return cursor.rowcount


def list_campaigns(db, limit=None, status="all", archived=False, search=""):
    from ponto_apoio.services.students import normalize_search
    query = """
        SELECT c.*, COUNT(s.id) AS total,
               SUM(CASE WHEN s.status = 'sent' THEN 1 ELSE 0 END) AS sent
        FROM campaigns c
        LEFT JOIN sends s ON s.campaign_id = c.id
        WHERE (c.archived_at IS NOT NULL) = ? AND (? = 'all' OR c.status = ?)
        GROUP BY c.id
        ORDER BY c.created_at DESC
    """
    params = [int(archived), status, status]
    if limit is not None and not search:
        query += " LIMIT ?"
        params.append(limit)
    rows = db.execute(query, params).fetchall()
    terms = normalize_search(search).split()
    rows = [row for row in rows if all(term in normalize_search(row['title']) for term in terms)]
    return rows[:limit] if limit is not None else rows


def create_campaign(db, title, message_template):
    """Cria um outreach e atribui os alunos ativos existentes."""
    cursor = db.execute(
        "INSERT INTO campaigns (title, message_template) VALUES (?, ?)",
        (title, message_template),
    )
    campaign_id = cursor.lastrowid
    db.execute(
        """
        INSERT INTO sends (campaign_id, student_id)
        SELECT ?, id FROM students WHERE active = 1
        """,
        (campaign_id,),
    )
    return campaign_id


def edit_campaign(db, campaign_id, title, message_template):
    """Atualiza o título e a mensagem-base no mesmo outreach."""
    return db.execute(
        "UPDATE campaigns SET title=?, message_template=? WHERE id=? AND archived_at IS NULL",
        (title, message_template, campaign_id),
    ).rowcount > 0


def list_campaign_students(db, campaign_id):
    return db.execute(
        """
        SELECT s.*, se.status, se.opened_at, se.sent_at, se.message_preview_at_send
        FROM sends se
        JOIN students s ON s.id = se.student_id
        WHERE se.campaign_id = ?
        ORDER BY s.full_name COLLATE NOCASE, s.id
        """,
        (campaign_id,),
    ).fetchall()


def weekly_campaign_sends(db, week):
    """Lista envios confirmados na semana para a carteira ativa."""
    return db.execute(
        """
        SELECT se.student_id, se.campaign_id, c.title
        FROM sends se
        JOIN campaigns c ON c.id = se.campaign_id
        JOIN students s ON s.id = se.student_id AND s.active = 1
        WHERE se.status = 'sent' AND se.sent_at >= ? AND se.sent_at < ?
        ORDER BY se.sent_at DESC, se.campaign_id DESC
        """,
        (week.isoformat(), (week + timedelta(days=7)).isoformat()),
    ).fetchall()


def weekly_campaign_coverage(db, week):
    """Conta os alunos ativos alcançados por pelo menos um outreach na semana."""
    total = db.execute("SELECT COUNT(*) FROM students WHERE active = 1").fetchone()[0]
    reached = {send["student_id"] for send in weekly_campaign_sends(db, week)}
    return dict(week=week, total=total, reached=len(reached))


def set_send_status(db, campaign_id, student_id, status, timestamp, *, from_student=False):
    """Atualiza o status de um destinatário e registra os horários relevantes."""
    cursor = db.execute(
        """
        UPDATE sends
        SET status=:status,
            sent_at=CASE WHEN :status='sent' AND (status<>'sent' OR sent_at IS NULL) THEN :timestamp ELSE sent_at END,
            message_preview_at_send=CASE
                WHEN :status='sent' AND (status<>'sent' OR sent_at IS NULL) THEN (
                    SELECT REPLACE(c.message_template, '{nome}', s.first_name)
                    FROM campaigns c, students s
                    WHERE c.id=:campaign_id AND s.id=:student_id
                )
                ELSE message_preview_at_send
            END
        WHERE campaign_id=:campaign_id AND student_id=:student_id
          AND (:from_student = 0 OR sends.status IN ('pending', 'opened'))
          AND EXISTS (
              SELECT 1 FROM campaigns
              WHERE id=:campaign_id AND archived_at IS NULL AND (:from_student = 0 OR status='open')
          )
          AND EXISTS (SELECT 1 FROM students WHERE id=:student_id AND active=1)
        """,
        dict(status=status, timestamp=timestamp, campaign_id=campaign_id, student_id=student_id,
             from_student=from_student),
    )
    return cursor.rowcount > 0


def set_campaign_status(db, campaign_id, status):
    changed = db.execute(
        "UPDATE campaigns SET status=? WHERE id=? AND archived_at IS NULL",
        (status, campaign_id),
    ).rowcount > 0
    if changed and status == "open":
        db.execute(
            """
            INSERT OR IGNORE INTO sends (campaign_id, student_id)
            SELECT ?, id FROM students WHERE active = 1
            """,
            (campaign_id,),
        )
    return changed


def archive_campaign(db, campaign_id, archived_at):
    return db.execute(
        "UPDATE campaigns SET archived_at=? WHERE id=? AND archived_at IS NULL", (archived_at, campaign_id)
    ).rowcount > 0


def restore_campaign(db, campaign_id):
    """Restaura o histórico como encerrado, sem alterar os destinatários."""
    return db.execute(
        "UPDATE campaigns SET archived_at=NULL, status='closed' WHERE id=? AND archived_at IS NOT NULL",
        (campaign_id,),
    ).rowcount > 0
