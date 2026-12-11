@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PATH=%~dp0runtime\node;%~dp0runtime\python;%PATH%"

if not exist "runtime\electron\electron.exe" goto browser_mode
if not exist "app-electron\main.js" goto browser_mode

echo Starting VV-Agent ...
start "" "runtime\electron\electron.exe" "app-electron"
exit /b 0

:browser_mode
if not exist "runtime\python\python.exe" goto noruntime
if not exist "runtime\llama\llama-server.exe" goto noruntime
echo Starting VV-Agent (browser mode) ...
"runtime\python\python.exe" "app\server.py"
echo.
echo VV-Agent stopped.
pause
exit /b 0

:noruntime
echo.
echo  [ERROR] Runtime files are missing.
echo  Please make sure the whole VV-Agent folder was copied, including "runtime" and "models".
echo.
pause
exit /b 1