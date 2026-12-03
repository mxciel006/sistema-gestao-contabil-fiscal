@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Sistema Despesas - redefinir senha
python -m sistema_web.senha
pause
