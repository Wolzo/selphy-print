@echo off
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv || goto :err
  .venv\Scripts\python -m pip install -r requirements.txt || goto :err
)
start "" .venv\Scripts\pythonw app.py
exit /b
:err
echo Installazione non riuscita. Serve Python 3.10 o piu' recente (python.org).
pause
