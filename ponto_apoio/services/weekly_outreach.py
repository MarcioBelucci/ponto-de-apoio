"""Registro de outreach e resposta por aluno e semana."""

OUTREACH_TYPES = {
    "weekly": "Semanal",
    "ra": "RA",
    "personalized": "Personalizado",
}
RESPONSE_STATUSES = {
    "unanswered": "Não respondeu",
    "thanks": "Obrigado",
    "moderate": "Significativa moderada",
    "impactful": "Significativa de impacto",
}


def set_outreach_type(db, week, student_id, outreach_type):
    return db.execute(
        """
        INSERT INTO weekly_outreach (week_start, student_id, outreach_type)
        SELECT ?, id, ? FROM students WHERE id=? AND active=1
        ON CONFLICT (week_start, student_id) DO UPDATE SET outreach_type=excluded.outreach_type
        """,
        (week.isoformat(), outreach_type, student_id),
    ).rowcount > 0


def set_response_status(db, week, student_id, response_status):
    return db.execute(
        """
        INSERT INTO weekly_outreach (week_start, student_id, response_status)
        SELECT ?, id, ? FROM students WHERE id=? AND active=1
        ON CONFLICT (week_start, student_id) DO UPDATE SET response_status=excluded.response_status
        """,
        (week.isoformat(), response_status, student_id),
    ).rowcount > 0


def list_weekly_outreach(db, week, include_active):
    return db.execute(
        """
        SELECT students.id, students.full_name, students.active,
               weekly_outreach.outreach_type, weekly_outreach.response_status
        FROM students
        LEFT JOIN weekly_outreach ON weekly_outreach.student_id=students.id
                                 AND weekly_outreach.week_start=?
        WHERE (? AND students.active=1)
           OR weekly_outreach.outreach_type IS NOT NULL
           OR weekly_outreach.response_status IS NOT NULL
        ORDER BY students.full_name COLLATE NOCASE, students.id
        """,
        (week.isoformat(), include_active),
    ).fetchall()
