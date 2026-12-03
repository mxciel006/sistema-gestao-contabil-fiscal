@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Gerando o executavel AutomacaoDespesas9.exe ...
python -m pip install -r requirements.txt pyinstaller || goto erro
python -m PyInstaller --noconfirm --clean --windowed --name AutomacaoDespesas9 --add-data "modelo;modelo" app.py || goto erro
xcopy /E /I /Y "base" "dist\AutomacaoDespesas9\base" >nul
echo.
echo Pronto: dist\AutomacaoDespesas9\AutomacaoDespesas9.exe
echo Distribua a pasta dist\AutomacaoDespesas9 inteira (o .exe usa as subpastas base e _internal).
pause
exit /b 0
:erro
echo Falha ao gerar o executavel.
pause
exit /b 1
