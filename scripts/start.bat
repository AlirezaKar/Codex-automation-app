@echo off
setlocal
pushd "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\setup.bat first.
  popd
  exit /b 1
)
".venv\Scripts\python.exe" "main.py" %*
set "app_result=%errorlevel%"
popd
exit /b %app_result%
