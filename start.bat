@echo off
rem 薄壳：全部逻辑在 manage.py（start/stop/restart/status/交互菜单）
cd /d "%~dp0"
.venv\Scripts\python.exe manage.py %1
pause
