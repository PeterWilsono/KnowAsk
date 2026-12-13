@echo off
cd /d "%~dp0"
title KnowAsk Stop
where py >nul 2>nul && (py -3 stop.py & ping -n 3 127.0.0.1 >nul & exit /b 0)
where python >nul 2>nul && (python stop.py & ping -n 3 127.0.0.1 >nul & exit /b 0)
echo Python not found.
pause
