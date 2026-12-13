"""Validação e restauração offline de backups SQLite."""

import os
import socket
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path


REQUIRED_COLUMNS = {
    "students": {"id", "full_name", "first_name", "phone", "email", "program", "notes", "active", "created_at", "archived_at"},
    "campaigns": {"id", "title", "message_template", "created_at", "archived_at"},
    "sends": {"id", "campaign_id", "student_id", "status", "opened_at", "sent_at"},
}
OPTIONAL_COLUMNS = {
    "weekly_goals": {"week_start", "day", "target", "completed"},
    "weekly_outreach": {"week_start", "student_id", "outreach_type", "response_status"},
    "weekly_contacts": {"id", "week_start", "day", "student_id", "created_at"},
    "pending_imports": {"token", "rows_json", "created_at"},
    "import_reports": {"token", "added", "skipped", "details_json", "created_at"},
    "student_drops": {"id", "student_id", "week_start", "reason"},
    "student_merges": {"id", "source_id", "target_id", "snapshot", "created_at"},
}


@contextmanager
def reserve_port():
    """Impede outra instância local de iniciar durante a restauração."""
    guard = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        guard.bind(("127.0.0.1", 5000))
        guard.listen(1)
    except OSError as error:
        guard.close()
        raise ValueError("A porta 5000 está em uso. Feche o Ponto de Apoio e outros programas que a utilizem.") from error
    try:
        yield
    finally:
        guard.close()


def validate_backup(db):
    """Confere integridade e estrutura essencial, inclusive backups antigos."""
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("O backup não passou na verificação de integridade.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("O backup contém referências inválidas entre registros.")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, required in REQUIRED_COLUMNS.items():
        if table not in tables:
            raise ValueError("O arquivo não contém as tabelas necessárias do Ponto de Apoio.")
        columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
        if not required.issubset(columns):
            raise ValueError("O arquivo não possui a estrutura esperada do Ponto de Apoio.")
    for table, required in OPTIONAL_COLUMNS.items():
        if table in tables:
            columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
            if not required.issubset(columns):
                raise ValueError("O arquivo não possui a estrutura esperada do Ponto de Apoio.")


def sqlite_copy(source, destination):
    """Copia com prazo limitado caso outro processo mantenha um bloqueio."""
    deadline = time.monotonic() + 5
    def progress(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise TimeoutError("O banco está em uso. Feche o sistema e tente novamente.")
    source.backup(destination, pages=256, progress=progress, sleep=0.1)


def restore_backup(selected_file, current_file):
    """Restaura após criar cópia recuperável; retorna o caminho dessa cópia."""
    selected = Path(selected_file).resolve(strict=True)
    current = Path(current_file).resolve(strict=True)
    if os.path.samefile(selected, current):
        raise ValueError("Escolha um arquivo de backup diferente do banco atual.")
    for suffix in ("-wal", "-shm", "-journal"):
        if Path(str(current) + suffix).exists():
            raise ValueError("Existem arquivos de banco em uso. Feche o sistema e tente novamente.")
    temp_path = None
    source = sqlite3.connect(selected.as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        validate_backup(source)
        fd, name = tempfile.mkstemp(prefix="restauracao-", suffix=".db", dir=current.parent)
        os.close(fd)
        temp_path = Path(name)
        with closing(sqlite3.connect(temp_path)) as staged:
            sqlite_copy(source, staged)
            validate_backup(staged)

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        fd, name = tempfile.mkstemp(prefix=f"antes-da-restauracao-{stamp}-", suffix=".db", dir=current.parent)
        os.close(fd)
        previous = Path(name)
        try:
            with closing(sqlite3.connect(current.as_uri() + "?mode=ro", uri=True, timeout=5)) as existing, closing(sqlite3.connect(previous)) as saved:
                sqlite_copy(existing, saved)
                if saved.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise ValueError("Não foi possível confirmar a integridade da cópia dos dados atuais.")
        except Exception:
            previous.unlink(missing_ok=True)
            raise
        for suffix in ("-wal", "-shm", "-journal"):
            if Path(str(current) + suffix).exists():
                raise ValueError(f"O banco está em uso. A cópia dos dados atuais foi salva em: {previous}")
        try:
            os.replace(temp_path, current)
        except OSError as error:
            raise OSError(f"Não foi possível substituir o banco. A cópia dos dados atuais foi salva em: {previous}") from error
        temp_path = None
        return previous
    finally:
        source.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
