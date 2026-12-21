@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
title FTC Scouting Leaderboard (localhost)

set "PORT=8361"
if not "%~1"=="" set "PORT=%~1"

set "PY="
if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
) else (
    where python >nul 2>&1
    if not errorlevel 1 (
        set "PY=python"
    ) else (
        where py >nul 2>&1
        if not errorlevel 1 set "PY=py -3"
    )
)

if "!PY!"=="" (
    echo [ERROR] Python 3.10+ not found. Please install from https://www.python.org/downloads/
    pause
    exit /b 1
)

!PY! -c "import requests, numpy, docx" >nul 2>&1
if errorlevel 1 (
    echo [Setup] Installing Python dependencies into .venv ...
    if not exist ".venv\Scripts\python.exe" (
        !PY! -m venv .venv
        if errorlevel 1 (
            echo [ERROR] Failed to create virtual environment.
            pause
            exit /b 1
        )
    )
    set "PY=.venv\Scripts\python.exe"
    !PY! -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies. Check your network or pip mirror.
        pause
        exit /b 1
    )
)

echo Starting FTC Scouting Leaderboard at http://localhost:!PORT! ...
echo First run will sync live data from FTCScout API automatically.
echo Press Ctrl+C to stop.
echo.
!PY! server.py --host 127.0.0.1 --port !PORT! --ssl-port 0 --open
if errorlevel 1 pause
