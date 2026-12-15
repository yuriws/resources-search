@echo off
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist "runtime\python\python.exe" (
  echo Missing bundled Python. Extract the complete portable ZIP first.
  pause
  exit /b 1
)
"runtime\python\python.exe" -u portable.py %*
if errorlevel 1 pause
