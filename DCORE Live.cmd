@echo off
setlocal
cd /d "%~dp0"
title DCORE Discord - Ctrl+C para detener
python app.py
if errorlevel 1 pause
