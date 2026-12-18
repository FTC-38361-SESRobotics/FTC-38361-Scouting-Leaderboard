#!/usr/bin/env python3
"""
Silent single-instance watchdog for FTC 38361 Scouting Leaderboard.
Intended to be launched by pythonw.exe via Windows Startup (.vbs).
"""
import datetime
import os
import socket
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

LOG_FILE = os.path.join(DATA_DIR, "server.log")
PID_FILE = os.path.join(DATA_DIR, "server.pid")
PORT = 8361
HOST = "0.0.0.0"
PYTHON_EXE = os.path.join(os.path.dirname(sys.executable), "python.exe")
if not os.path.exists(PYTHON_EXE):
    PYTHON_EXE = sys.executable

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def write_log(msg: str):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 5 * 1024 * 1024:
            bak = LOG_FILE + ".old"
            if os.path.exists(bak):
                os.remove(bak)
            os.replace(LOG_FILE, bak)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def main():
    if port_in_use(PORT):
        write_log(f"Port {PORT} already listening; skipping duplicate launch.")
        return

    write_log(f"Watchdog started (pid={os.getpid()}).")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    while True:
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as logf:
                proc = subprocess.Popen(
                    [PYTHON_EXE, os.path.join(BASE_DIR, "server.py"), "--host", HOST, "--port", str(PORT), "--ssl-port", "0"],
                    cwd=BASE_DIR,
                    stdout=logf,
                    stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW,
                    env=env,
                )
            with open(PID_FILE, "w", encoding="utf-8") as pf:
                pf.write(f"{os.getpid()}\n{proc.pid}\n")
            write_log(f"Started server.py (pid={proc.pid}) on {HOST}:{PORT}.")
            code = proc.wait()
            write_log(f"server.py exited with code {code}; restarting in 5s...")
        except Exception as e:
            write_log(f"Watchdog error: {e}; retrying in 5s...")
        time.sleep(5)


if __name__ == "__main__":
    main()
