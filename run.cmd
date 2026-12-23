@echo off
rem First run sets up; later runs just start. Extra words are passed on, for example: run.cmd demo
setlocal
cd /d "%~dp0"
if exist .venv\ready goto start
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo JobFriend needs Python 3.11 or newer: https://www.python.org/downloads/
  pause
  exit /b 1
)
echo Setting up. This takes a few minutes the first time.
%PY% -m venv .venv || goto failed
.venv\Scripts\python.exe -m pip install --quiet -e . || goto failed
echo ready> .venv\ready
:start
.venv\Scripts\python.exe -m jobfriend %*
if errorlevel 1 pause
exit /b
:failed
echo Set-up did not finish. The message above says why.
pause
exit /b 1
