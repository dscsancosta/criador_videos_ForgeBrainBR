@echo off
title ForgeBrain BR Studio
cd /d "%~dp0"
if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"

for /f %%p in ('python -c "import socket; p=next(p for p in range(8501,8600) if socket.socket().connect_ex(('127.0.0.1',p))!=0); print(p)"') do set PORT=%%p
if "%PORT%"=="" set PORT=8505

echo Iniciando ForgeBrain BR Studio em http://localhost:%PORT%
echo Para encerrar, clique em "Encerrar" na barra lateral ou feche esta janela.
python -m streamlit run app.py --server.port %PORT% --server.headless false
if errorlevel 1 pause
