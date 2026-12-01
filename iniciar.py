"""Inicialização local para o atalho do Windows."""

import sys
import threading
import webbrowser


def main():
    if sys.argv[1:] == ["--restaurar"]:
        from restaurar import main as restore

        restore()
        return 0
    try:
        from werkzeug.serving import make_server
        from ponto_apoio import create_app
        from ponto_apoio.instance_lock import InstanceBusyError, instance_lock
    except ImportError:
        print("Dependências não encontradas. Consulte a primeira instalação no README.")
        return 1

    try:
        with instance_lock():
            try:
                server = make_server("127.0.0.1", 5000, create_app())
            except (OSError, SystemExit):
                print("Não foi possível iniciar na porta 5000. Verifique se outro programa está usando essa porta.")
                return 1
            try:
                address = "http://127.0.0.1:5000"
                print(f"Ponto de Apoio iniciado em {address}")
                print("Mantenha esta janela aberta. Para encerrar, pressione Ctrl+C.")
                threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nSistema encerrado.")
            finally:
                server.server_close()
    except (InstanceBusyError, OSError) as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
