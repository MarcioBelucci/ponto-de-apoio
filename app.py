"""Ponto de entrada do Ponto de Apoio."""

import atexit
from contextlib import ExitStack
from ponto_apoio import create_app
from ponto_apoio.instance_lock import instance_lock


_lock = ExitStack()
_lock.enter_context(instance_lock())
try:
    app = create_app()
except BaseException:
    _lock.close()
    raise
atexit.register(_lock.close)


if __name__ == "__main__":
    try:
        app.run(host="127.0.0.1", port=5000, debug=False)
    finally:
        _lock.close()
