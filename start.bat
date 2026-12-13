@echo off
cd /d "%~dp0"
if not exist .env copy .env.example .env
if not exist .venv\Scripts\python.exe py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python app.py
pause
