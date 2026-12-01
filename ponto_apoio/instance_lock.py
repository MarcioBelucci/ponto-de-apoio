"""Exclusão mútua entre a aplicação e a restauração do banco local."""

import errno
import os
from contextlib import contextmanager
from pathlib import Path
from ponto_apoio.data_location import data_directory

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class InstanceBusyError(Exception):
    """Outra instância da aplicação ou do restaurador está em execução."""


@contextmanager
def instance_lock(lock_path=None):
    """Mantém uma trava do sistema operacional até o fim do contexto."""
    path = Path(lock_path) if lock_path is not None else data_directory() / ".ponto-apoio.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as lock_file:
        if os.fstat(lock_file.fileno()).st_size == 0:
            lock_file.write(b"\0")
            lock_file.flush()
        lock_file.seek(0)
        try:
            if os.name == "nt":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(error, "winerror", None) in (33, 36):
                raise InstanceBusyError("O Ponto de Apoio ou o restaurador já está em execução. Feche-o e tente novamente.") from error
            raise
        try:
            yield
        finally:
            lock_file.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
