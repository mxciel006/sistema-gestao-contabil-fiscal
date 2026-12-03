@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Sistema de Gestao Contabil e Fiscal - servidor (feche esta janela para desligar)
where python >nul 2>nul || (echo Python nao encontrado. Instale o Python 3.11+ marcando "Add python.exe to PATH". & pause & exit /b 1)
python -c "import flask, waitress, argon2, reportlab, python_calamine, openpyxl, cryptography" 2>nul || (echo Instalando dependencias... & python -m pip install -r requirements.txt || (echo Falha ao instalar dependencias. & pause & exit /b 1))
if not exist "dados_sistema\sistema.db" python seed_demo.py
python -m sistema_web %*
pause
