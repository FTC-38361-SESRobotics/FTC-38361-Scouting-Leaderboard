@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting FTC Leaderboard Server on http://127.0.0.1:8361 (0.0.0.0:8361)...
echo OpenFRP tunnel target: 127.0.0.1:8361 -> csoh.online
python server.py --host 0.0.0.0 --port 8361
pause
