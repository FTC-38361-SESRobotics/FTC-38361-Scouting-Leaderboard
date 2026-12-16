@echo off
chcp 65001 >nul
set PIDFILE=D:\Code\ftc-leaderboard\data\server.pid
if not exist "%PIDFILE%" (
  echo 未找到运行中的 PID 文件。
  pause
  exit /b 0
)
for /f "usebackq delims=" %%p in ("%PIDFILE%") do (
  taskkill /PID %%p /F /T >nul 2>&1
)
del /f /q "%PIDFILE%" >nul 2>&1
echo 已停止 FTC 38361 榜单后台服务。
