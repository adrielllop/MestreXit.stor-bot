#!/usr/bin/env bash
set -e
python3 -m pip install --no-cache-dir -r requirements.txt
exec python3 bot.py
