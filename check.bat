@echo off
cd /d "%~dp0"
set "PY=.venv\Scripts"
if exist python\python.exe set "PY=python"
echo Close Flugs before running this check.
pause
%PY%\python -m flugs.check
pause
