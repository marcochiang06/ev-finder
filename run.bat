@echo off
cd /d "%~dp0"
python ev_finder.py --doubles --html %*
pause
