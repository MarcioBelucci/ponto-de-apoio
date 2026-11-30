@echo off
cd /d "%~dp0"
title Restaurar backup - Ponto de Apoio
if not exist ".venv\Scripts\python.exe" (
    echo Ambiente Python nao encontrado. Consulte a primeira instalacao no README.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" restaurar.py
if errorlevel 1 (
    echo Nao foi possivel iniciar o restaurador.
    pause
)
