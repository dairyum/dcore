@echo off
setlocal
cd /d "%~dp0"
title DCORE Dashboard - Ctrl+C para detener
python dashboard/app.py
if errorlevel 1 pause
