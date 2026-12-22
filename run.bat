@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
if not exist ".env" goto setup
goto start
:setup
call scripts\setup.bat
if errorlevel 1 goto failed
:start
call scripts\start.bat %*
set "result=%errorlevel%"
popd
exit /b %result%
:failed
popd
exit /b 1
