@echo off
title Mini-Office 3D — Autonomous Virtual Company OS
cd /d "%~dp0"
echo Starting Mini-Office 3D Server on http://127.0.0.1:8765 ...
powershell -NoProfile -Command "if (-not (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)) { Start-Process -FilePath 'py' -ArgumentList '-3','office/server.py' -WindowStyle Hidden }"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:8765"
