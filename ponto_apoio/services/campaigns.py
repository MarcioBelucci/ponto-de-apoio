"""Regras de negócio para outreaches e envios."""

from datetime import timedelta


STUDENT_GROUPS = {"pc": "PC", "cd": "C&D", "": "Sem grupo"}
CAMPAIGN_AUDIENCES = {"all": "Todos", "pc": STUDENT_GROUPS["pc"], "cd": STUDENT_GROUPS["cd"]}
SEND_STATUSES = {"pending": "Pendente", "opened": "Aberto", "sent": "Enviado", "skip": "Não enviar"}


def campaign_by_id(db, campaign_id, include_archived=False):
    return db.execute(
        "SELECT * FROM campaigns WHERE id = ? AND (archived_at IS NULL OR ? = 1)", (campaign_id, include_archived)
    ).fetchone()


def add_student_to_open_campaigns(db, student_id):
    """Inclui um aluno nos outreaches em andamento do seu público."""
    cursor = db.execute(
        """
        INSERT OR IGNORE INTO sends (campaign_id, student_id)
        SELECT c.id, s.id
        FROM campaigns c JOIN students s ON s.id = ?
        WHERE c.status = 'open' AND c.archived_at IS NULL AND s.active = 1
          AND (c.audience = 'all' OR c.audience = s.student_group)
        """,
        (student_id,),
    )
    return cursor.rowcount


def remove_pending_outside_audience(db, *, student_id=None, campaign_id=None):
    """Retira destinatários incompatíveis sem excluir histórico ou decisões anteriores."""
    db.execute(
        """
        DELETE FROM sends
        WHERE status = 'pending' AND sent_at IS NULL AND opened_at IS NULL
          AND (:student_id IS NULL OR student_id = :student_id)
          AND (:campaign_id IS NULL OR campaign_id = :campaign_id)
          AND EXISTS (
              SELECT 1 FROM campaigns c JOIN students s ON s.id = sends.student_id
              WHERE c.id = sends.campaign_id AND c.status = 'open' AND c.archived_at IS NULL
                AND c.audience <> 'all' AND c.audience <> s.student_group
          )
        """,
        dict(student_id=student_id, campaign_id=campaign_id),
    )


def active_student_counts_by_group(db):
    counts = {group: 0 for group in STUDENT_GROUPS}
    for row in db.execute("SELECT student_group, COUNT(*) FROM students WHERE active = 1 GROUP BY student_group"):
        counts[row[0]] = row[1]
    return counts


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


def add_active_campaign_recipients(db, campaign_id):
    db.execute(
        """
        INSERT OR IGNORE INTO sends (campaign_id, student_id)
        SELECT c.id, s.id FROM campaigns c JOIN students s ON s.active = 1
        WHERE c.id = ? AND (c.audience = 'all' OR c.audience = s.student_group)
        """,
        (campaign_id,),
    )


def create_campaign(db, title, message_template, audience="all"):
    """Cria um outreach e inclui os alunos ativos do público escolhido."""
    cursor = db.execute(
        "INSERT INTO campaigns (title, message_template, audience) VALUES (?, ?, ?)",
        (title, message_template, audience),
    )
    campaign_id = cursor.lastrowid
    add_active_campaign_recipients(db, campaign_id)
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
        SELECT se.student_id, se.campaign_id, c.title, s.student_group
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
    totals = active_student_counts_by_group(db)
    reached = {group: set() for group in STUDENT_GROUPS}
    for send in weekly_campaign_sends(db, week):
        reached[send["student_group"]].add(send["student_id"])
    groups = [
        dict(label=label, total=totals[group], reached=len(reached[group]))
        for group, label in STUDENT_GROUPS.items()
        if group or totals[group]
    ]
    return dict(week=week, total=sum(totals.values()),
                reached=sum(len(students) for students in reached.values()), groups=groups)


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
              SELECT 1 FROM campaigns c JOIN students s ON s.id = :student_id
              WHERE c.id = :campaign_id AND c.archived_at IS NULL
                AND (:from_student = 0 OR c.status = 'open') AND s.active = 1
                AND (c.audience = 'all' OR c.audience = s.student_group)
          )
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
        remove_pending_outside_audience(db, campaign_id=campaign_id)
        add_active_campaign_recipients(db, campaign_id)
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
