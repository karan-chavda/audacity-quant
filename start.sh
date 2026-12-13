#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
[ -f .env ] || (umask 077; cp .env.example .env)
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
