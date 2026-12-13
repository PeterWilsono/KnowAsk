@echo off
cd /d "%~dp0"
title KnowAsk Launcher
where py >nul 2>nul && (start "KnowAsk" /min py -3 start.py & exit /b 0)
where python >nul 2>nul && (start "KnowAsk" /min python start.py & exit /b 0)
echo Python not found. Install it from https://www.python.org/downloads/
pause
