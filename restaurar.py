"""Assistente gráfico de restauração, executado com a aplicação fechada."""

import sqlite3
import tkinter as tk
from contextlib import closing
from pathlib import Path
from tkinter import filedialog, messagebox

from ponto_apoio.data_location import data_directory
from ponto_apoio.restore_backup import reserve_port, restore_backup, validate_backup
from ponto_apoio.instance_lock import InstanceBusyError, instance_lock


def main():
    root = tk.Tk()
    root.withdraw()
    current = data_directory() / "outreaches.db"
    try:
        if not current.is_file():
            raise ValueError("O banco atual não foi encontrado. Inicie o sistema uma vez antes de restaurar.")
        with instance_lock(), reserve_port():
            selected = filedialog.askopenfilename(
                title="Selecione o backup do Ponto de Apoio",
                filetypes=[("Banco SQLite", "*.db"), ("Todos os arquivos", "*.*")],
            )
            if not selected:
                return
            selected_path = Path(selected).resolve(strict=True)
            if selected_path.samefile(current):
                raise ValueError("Escolha um backup diferente do banco atual.")
            with closing(sqlite3.connect(selected_path.as_uri() + "?mode=ro", uri=True)) as source:
                validate_backup(source)
            if not messagebox.askyesno(
                "Confirmar restauração",
                "O sistema voltará aos dados salvos no backup selecionado. Alterações posteriores não estarão na base restaurada.\n\n"
                f"Uma cópia do banco atual será guardada em:\n{current.parent}\n\nDeseja continuar?",
                icon="warning",
            ):
                return
            previous = restore_backup(selected_path, current)
        messagebox.showinfo("Restauração concluída", f"O backup foi restaurado.\n\nA cópia dos dados anteriores está em:\n{previous}\n\nVocê já pode iniciar o Ponto de Apoio.")
    except (InstanceBusyError, ValueError, OSError, sqlite3.Error, TimeoutError) as error:
        messagebox.showerror("Não foi possível restaurar", str(error))
    finally:
        root.destroy()


if __name__ == "__main__":
    main()
