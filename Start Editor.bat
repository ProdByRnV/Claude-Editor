@echo off
title Claude Editor
cd /d "%~dp0App"
where py >nul 2>nul && (py -3 server.py & goto done)
where python >nul 2>nul && (python server.py & goto done)
echo Claude Editor needs Python 3. Install it from python.org, then try again.
:done
if errorlevel 1 pause
