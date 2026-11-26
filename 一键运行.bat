@echo off
setlocal
cd /d "%~dp0"
set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%POWERSHELL%" set "POWERSHELL=powershell.exe"

"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\start_web.ps1"
set "RESULT=%ERRORLEVEL%"

if not "%RESULT%"=="0" echo The web app stopped or failed to start. Review the message above.
echo.
echo This window will stay open so you can read the message.
pause
exit /b %RESULT%
