@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo Python nao encontrado. Instale o Python 3.9+ marcando "Add python.exe to PATH". & pause & exit /b 1)
python -c "import python_calamine, openpyxl" 2>nul || (echo Instalando dependencias... & python -m pip install -r requirements.txt || (echo Falha ao instalar dependencias. & pause & exit /b 1))
start "" pythonw "%~dp0app.py"
