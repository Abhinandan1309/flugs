@echo off
cd /d "%~dp0"
set "PY=.venv\Scripts"
if exist python\python.exe set "PY=python"
if not exist %PY%\python.exe (
  echo Open run.bat once first, to set Flugs up.
  pause
  exit /b 1
)
echo Close Flugs first if it is open. Windows will ask for permission.
start "" %PY%\pythonw.exe -m flugs --admin
exit /b 0
