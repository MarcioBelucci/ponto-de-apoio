"""Metas e progresso de cada semana, separados do controle de outreaches."""

from datetime import date, timedelta

ACTIVITIES = (
    ("Meta semanal", "Outreaches personalizados", 5),
    ("Meta semanal", "Outreaches personalizados", 5),
    ("Quarta-feira", "Convites para reunião", 3),
    ("Quinta-feira", "Mensagens de parabéns", 5),
)


GOAL_DAYS = (0, 2, 3)
FOLLOW_UP_TYPES = {
    4: "Padrão",
    0: "1 Pillar - Personalizado",
    2: "2 Pillar - Convite à chamada de vídeo",
    3: "3 Pillar - Mensagem de parabéns",
}


def monday(day):
    return day - timedelta(days=day.weekday())


def ensure_week(db, week):
    db.executemany(
        "INSERT OR IGNORE INTO weekly_goals (week_start, day, target) VALUES (?, ?, ?)",
        [(week.isoformat(), index, activity[2]) for index, activity in enumerate(ACTIVITIES)],
    )
    db.commit()


def week_summary(db, week):
    rows = db.execute(
        """
        SELECT CASE WHEN day=1 THEN 0 ELSE day END AS goal_day,
               SUM(target) AS target, SUM(completed) AS completed
        FROM weekly_goals WHERE week_start=? GROUP BY goal_day ORDER BY goal_day
        """,
        (week.isoformat(),),
    ).fetchall()
    result = []
    for row in rows:
        day = row["goal_day"]
        last_day = 1 if day == 0 else day
        contacts = db.execute(
            """
            WITH matches AS (
                SELECT student_id, id FROM weekly_contacts WHERE week_start=:week AND day BETWEEN :day AND :last_day
                UNION ALL
                SELECT student_id, NULL FROM weekly_outreach WHERE week_start=:week AND follow_up_day BETWEEN :day AND :last_day
            )
            SELECT MAX(matches.id) AS id, students.id AS student_id, students.full_name, students.active
            FROM matches JOIN students ON students.id=matches.student_id
            GROUP BY students.id
            ORDER BY students.full_name COLLATE NOCASE
            """,
            {"week": week.isoformat(), "day": day, "last_day": last_day},
        ).fetchall()
        result.append(dict(day=day, day_name=ACTIVITIES[day][0],
                           activity=ACTIVITIES[day][1], target=row['target'],
                           completed=row['completed'] + len(contacts), legacy=row['completed'], contacts=contacts))
    return result


def add_contact(db, week, day, student_id):
    # Older forms and records may still refer to Tuesday as a separate goal.
    day = 0 if day == 1 else day
    last_day = 1 if day == 0 else day
    db.execute(
        """
        WITH recorded AS (
            SELECT student_id FROM weekly_contacts
            WHERE week_start=:week AND day BETWEEN :day AND :last_day
            UNION
            SELECT student_id FROM weekly_outreach
            WHERE week_start=:week AND follow_up_day BETWEEN :day AND :last_day
        )
        INSERT OR IGNORE INTO weekly_contacts (week_start, day, student_id)
        SELECT :week, :day, id FROM students WHERE id=:student AND active=1
          AND NOT EXISTS (SELECT 1 FROM recorded WHERE student_id=:student)
          AND (SELECT COUNT(*) FROM recorded) < (
              SELECT SUM(target) - SUM(completed)
              FROM weekly_goals WHERE week_start=:week AND day BETWEEN :day AND :last_day
          )
        """,
        {"week": week.isoformat(), "day": day, "last_day": last_day, "student": student_id},
    )
    # SQLite does not expose rowcount for statements that start with a CTE.
    return db.execute("SELECT changes()").fetchone()[0] > 0


def remove_contact(db, week, contact_id):
    db.execute(
        """
        WITH selected AS MATERIALIZED (
            SELECT student_id, day FROM weekly_contacts WHERE id=:id AND week_start=:week
        )
        DELETE FROM weekly_contacts WHERE week_start=:week AND EXISTS (
            SELECT 1 FROM selected
            WHERE selected.student_id=weekly_contacts.student_id
              AND (selected.day=weekly_contacts.day OR (selected.day IN (0, 1) AND weekly_contacts.day IN (0, 1)))
        )
        """,
        {"week": week.isoformat(), "id": contact_id},
    )
    return db.execute("SELECT changes()").fetchone()[0] > 0


def change_count(db, week, day, delta):
    cursor = db.execute(
        """UPDATE weekly_goals SET completed=completed + ?
           WHERE week_start=? AND day=?
           AND ((? = 1 AND completed < target) OR (? = -1 AND completed > 0))""",
        (delta, week.isoformat(), day, delta, delta),
    )
    return cursor.rowcount > 0


def set_targets(db, week, targets):
    db.executemany("UPDATE weekly_goals SET target=? WHERE week_start=? AND day=?",
                   [(target, week.isoformat(), day) for day, target in {**targets, 1: 0}.items()])
