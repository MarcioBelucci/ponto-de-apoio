"""Avisos semanais e links permanentes da base de conhecimento."""

from datetime import date
from urllib.parse import urlsplit

from flask import abort, flash, g, redirect, request, url_for

from ponto_apoio.services.weekly_goals import monday


SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_notices (
    id INTEGER PRIMARY KEY,
    week_start TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    highlighted INTEGER NOT NULL DEFAULT 0 CHECK(highlighted IN (0, 1)),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1))
);
CREATE UNIQUE INDEX IF NOT EXISTS pilot_notice_highlight
    ON pilot_notices(week_start) WHERE highlighted=1 AND archived=0;
CREATE TABLE IF NOT EXISTS pilot_kb_links (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1))
);
"""


def list_notices(db, week):
    return db.execute("""
        SELECT id, title, message, url, highlighted FROM pilot_notices
        WHERE week_start=? AND archived=0
        ORDER BY highlighted DESC, id DESC
    """, (week.isoformat(),)).fetchall()


def list_kb_links(db):
    return db.execute("""
        SELECT id, title, url FROM pilot_kb_links WHERE archived=0
        ORDER BY LOWER(title), id
    """).fetchall()


def valid_link(value):
    if not value or len(value) > 2048 or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname) and parsed.username is None
    except ValueError:
        return False


def register_pilot_board(app, get_db, current_week):
    def board_context():
        if g.account["role"] != "supervisor":
            abort(403)
        try:
            week = date.fromisoformat(request.form.get("week", ""))
        except ValueError:
            abort(400)
        if week != monday(week) or week > current_week():
            abort(400)
        destination = url_for(
            "pilot_weekly", week=week.isoformat(), mentor=request.form.get("mentor", type=int),
            _anchor="pilot-board",
        )
        return week.isoformat(), destination

    @app.post("/avisos", defaults={"notice_id": None})
    @app.post("/avisos/<int:notice_id>")
    def pilot_save_notice(notice_id):
        week, destination = board_context()
        archive = request.form.get("action") == "archive"
        title = " ".join(request.form.get("title", "").split())
        message = request.form.get("message", "").strip()
        url = request.form.get("url", "").strip()
        highlighted = int(request.form.get("highlighted") == "1")
        if archive and notice_id is None:
            abort(400)
        if not archive and (not title or len(title) > 120 or not message or len(message) > 2000
                            or (url and not valid_link(url))):
            flash("Informe título, mensagem e, se incluir um link, use um endereço HTTP ou HTTPS válido.", "error")
            return redirect(destination)

        db = get_db()
        with db.transaction():
            if notice_id is not None and not db.execute(
                "SELECT 1 FROM pilot_notices WHERE id=? AND week_start=? AND archived=0", (notice_id, week),
            ).fetchone():
                abort(404)
            if archive:
                db.execute("UPDATE pilot_notices SET archived=1, highlighted=0 WHERE id=?", (notice_id,))
            else:
                if highlighted:
                    db.execute("UPDATE pilot_notices SET highlighted=0 WHERE week_start=? AND highlighted=1", (week,))
                if notice_id is None:
                    db.execute("""
                        INSERT INTO pilot_notices (week_start, title, message, url, highlighted)
                        VALUES (?, ?, ?, ?, ?)
                    """, (week, title, message, url, highlighted))
                else:
                    db.execute("""
                        UPDATE pilot_notices SET title=?, message=?, url=?, highlighted=? WHERE id=?
                    """, (title, message, url, highlighted, notice_id))
        flash("Aviso arquivado." if archive else "Aviso salvo.", "success")
        return redirect(destination)

    @app.post("/kbs", defaults={"link_id": None})
    @app.post("/kbs/<int:link_id>")
    def pilot_save_kb(link_id):
        _, destination = board_context()
        archive = request.form.get("action") == "archive"
        title = " ".join(request.form.get("title", "").split())
        url = request.form.get("url", "").strip()
        if archive and link_id is None:
            abort(400)
        if not archive and (not title or len(title) > 120 or not valid_link(url)):
            flash("Informe o título da KB e um endereço HTTP ou HTTPS válido.", "error")
            return redirect(destination)

        db = get_db()
        with db.transaction():
            if link_id is None:
                db.execute("INSERT INTO pilot_kb_links (title, url) VALUES (?, ?)", (title, url))
            elif archive:
                if not db.execute(
                    "UPDATE pilot_kb_links SET archived=1 WHERE id=? AND archived=0", (link_id,),
                ).rowcount:
                    abort(404)
            elif not db.execute(
                "UPDATE pilot_kb_links SET title=?, url=? WHERE id=? AND archived=0", (title, url, link_id),
            ).rowcount:
                abort(404)
        flash("Link da KB arquivado." if archive else "Link da KB salvo.", "success")
        return redirect(destination)
