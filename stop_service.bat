@echo off
set PIDFILE=D:\Code\ftc-leaderboard\data\server.pid
if not exist "%PIDFILE%" (
  echo No running PID file found.
  exit /b 0
)
for /f "usebackq delims=" %%p in ("%PIDFILE%") do (
  taskkill /PID %%p /F /T >nul 2>&1
)
del /f /q "%PIDFILE%" >nul 2>&1
echo Stopped FTC 38361 leaderboard service.
