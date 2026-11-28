@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "EPDM_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%EPDM_PYTHON%" set "EPDM_PYTHON=python"
"%EPDM_PYTHON%" -m epdm.manager --open
if errorlevel 1 pause

