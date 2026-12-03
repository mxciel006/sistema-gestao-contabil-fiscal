@echo off
rem Instala o necessário para ler PDFs na tela "NF de Serviços" (Dep. Contábil):
rem   1) bibliotecas Python pypdf e pypdfium2 (versões do requirements.txt)
rem   2) Tesseract OCR (winget, pacote UB-Mannheim.TesseractOCR) para PDFs escaneados
rem   3) modelo de português (tessdata_fast/por.traineddata) em ocr\tessdata, ao lado do sistema
rem Rodar UMA vez no PC que roda o servidor. Depois reinicie o sistema.
cd /d "%~dp0"
echo [1/3] Bibliotecas Python...
python -m pip install --disable-pip-version-check pypdf==5.4.0 pypdfium2==4.30.0 || goto erro
echo [2/3] Tesseract OCR...
if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" (
  echo     ja instalado.
) else (
  winget install --id UB-Mannheim.TesseractOCR -e --silent --accept-source-agreements --accept-package-agreements || goto erro
)
echo [3/3] Modelo de portugues...
if not exist "ocr\tessdata" mkdir "ocr\tessdata"
if not exist "ocr\tessdata\eng.traineddata" copy /y "C:\Program Files\Tesseract-OCR\tessdata\eng.traineddata" "ocr\tessdata\" >nul
if not exist "ocr\tessdata\osd.traineddata" copy /y "C:\Program Files\Tesseract-OCR\tessdata\osd.traineddata" "ocr\tessdata\" >nul
if not exist "ocr\tessdata\por.traineddata" powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing 'https://github.com/tesseract-ocr/tessdata_fast/raw/main/por.traineddata' -OutFile 'ocr\tessdata\por.traineddata'" || goto erro
"C:\Program Files\Tesseract-OCR\tesseract.exe" --tessdata-dir ocr\tessdata --list-langs
echo.
echo OCR pronto. Reinicie o sistema.
pause
exit /b 0
:erro
echo.
echo Falhou. Veja a mensagem acima.
pause
exit /b 1
