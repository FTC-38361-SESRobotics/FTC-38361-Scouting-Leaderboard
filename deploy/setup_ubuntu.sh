#!/usr/bin/env bash
set -euo pipefail

# One-shot Ubuntu systemd setup for FTC 38361 Scouting Leaderboard
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$USER}"
SERVICE_NAME="ftc-leaderboard"

echo "==> App directory: $APP_DIR (user: $RUN_USER)"

if ! python3 -c "import ensurepip" >/dev/null 2>&1; then
  echo "==> Installing python3-venv..."
  sudo apt-get update -qq
  sudo apt-get install -y python3-venv python3-pip
fi

if [ ! -d "$APP_DIR/.venv" ]; then
  echo "==> Creating Python virtualenv..."
  python3 -m venv "$APP_DIR/.venv"
fi

echo "==> Installing Python dependencies..."
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" -q

UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
echo "==> Writing systemd service: $UNIT_FILE"
sudo tee "$UNIT_FILE" >/dev/null <<EOF
[Unit]
Description=FTC 38361 Scouting Leaderboard Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONIOENCODING=utf-8
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/server.py --host 0.0.0.0 --port 8361
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "==> Enabling and starting ${SERVICE_NAME}..."
sudo systemctl daemon-reload
sudo systemctl enable --now "${SERVICE_NAME}"

sleep 2
if curl -fsS http://127.0.0.1:8361/api/data >/dev/null; then
  echo "==> OK! Service is live on http://127.0.0.1:8361"
  echo "    Check status:  sudo systemctl status ${SERVICE_NAME}"
  echo "    Follow logs:   journalctl -u ${SERVICE_NAME} -f"
  echo "    Next step:     Stop OpenFRP tunnel #1244604 on Windows, then start it on this Ubuntu host."
else
  echo "!! Service did not respond on 127.0.0.1:8361 yet. Inspect logs:"
  echo "   journalctl -u ${SERVICE_NAME} -n 50 --no-pager"
  exit 1
fi
