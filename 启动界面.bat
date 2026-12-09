@echo off
chcp 65001 >nul
setlocal
set ROOT=%~dp0
if "%ROOT:~-1%"=="\" set ROOT=%ROOT:~0,-1%
cd /d "%ROOT%"

REM subgen GUI launcher
if not exist ".venv\Scripts\pythonw.exe" (
  echo [X] 未找到运行环境，请先双击 install.bat 完成安装
  pause & exit /b 1
)

if not exist "out" mkdir "out"

REM start is required: without it cmd waits for pythonw, leaving a black
REM console window open that looks like a hang.
start "" ".venv\Scripts\pythonw.exe" -m subgen.gui_main

REM Wait for the process (label loop instead of for/timeout: timeout needs an
REM interactive console and silently returns at once in some hosts, which made
REM the check fail and spawn a second window).
set TRIES=0
:wait
ping -n 2 127.0.0.1 >nul
tasklist /FI "IMAGENAME eq pythonw.exe" 2>nul | find /I "pythonw.exe" >nul
if not errorlevel 1 goto :ok
set /a TRIES+=1
if %TRIES% lss 12 goto :wait

echo [!] 界面未能启动，正在显示诊断信息...
echo     日志：%ROOT%\out\gui_start.log
echo.
".venv\Scripts\python.exe" -m subgen.gui_main
echo.
pause
goto :eof

:ok
endlocal
