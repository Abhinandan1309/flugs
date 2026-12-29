@echo off
cd /d "%~dp0"
set "PY=.venv\Scripts"
if exist python\python.exe set "PY=python"
if exist python\python.exe goto start
if exist .venv\ready.txt fc /b requirements.txt .venv\ready.txt >nul && goto start
.venv\Scripts\python -m pip --version >nul 2>nul && goto install
set "BASE="
for %%v in (3.14 3.13 3.12) do if not defined BASE py -%%v -c "" >nul 2>nul && set "BASE=py -%%v"
if not defined BASE python -c "import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))" >nul 2>nul && set "BASE=python"
if not defined BASE goto nopython
echo Setting up Flugs for the first time. This can take a few minutes.
%BASE% -m venv --clear .venv || goto fail
:install
echo Installing what Flugs needs.
.venv\Scripts\python -m pip install -r requirements.txt || goto fail
.venv\Scripts\python -c "import PySide6.QtWidgets, onnxruntime, faster_whisper, sounddevice" || goto fail
copy /y requirements.txt .venv\ready.txt >nul
:start
start "" %PY%\pythonw.exe -m flugs
exit /b 0
:nopython
echo Flugs needs Python 3.12, 3.13 or 3.14, 64-bit: https://www.python.org/downloads/windows/
echo While installing it, tick "Add python.exe to PATH". Then open run.bat again.
pause
exit /b 1
:fail
echo Setup didn't finish. The lines above say why. Check the internet connection, then open run.bat again.
pause
exit /b 1
