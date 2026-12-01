"""Local dos dados persistentes na versão de desenvolvimento e na portátil."""

import os
import sys
from pathlib import Path


def data_directory():
    if getattr(sys, "frozen", False):
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "Ponto de Apoio MLP"
    return Path(__file__).resolve().parent.parent / "data"
