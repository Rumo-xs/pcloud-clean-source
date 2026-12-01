@echo off
chcp 65001 >nul
title PyCloud Launcher
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" launcher.py
pause
