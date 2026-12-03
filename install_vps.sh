#!/usr/bin/env bash
set -euo pipefail

BOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_USER="${SUDO_USER:-$(whoami)}"

echo "=== 1/4 Memasang Python & venv di $BOT_DIR ==="
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv

echo "=== 2/4 Membuat virtualenv & install library ==="
python3 -m venv "$BOT_DIR/.venv"
"$BOT_DIR/.venv/bin/pip" install --upgrade pip
"$BOT_DIR/.venv/bin/pip" install -r "$BOT_DIR/requirements.txt"

echo "=== 3/4 Tes koneksi Twelve Data & Telegram ==="
"$BOT_DIR/.venv/bin/python" "$BOT_DIR/main.py" --test-telegram

echo "=== 4/4 Mengaktifkan service 24/7 (systemd) ==="
SERVICE_FILE="/etc/systemd/system/gold-signal-bot.service"
sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=Gold H1+M15 Telegram Signal Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$BOT_DIR
ExecStart=$BOT_DIR/.venv/bin/python $BOT_DIR/main.py
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now gold-signal-bot
echo "=== SELESAI! Bot sudah jalan 24/7. Cek log: sudo journalctl -u gold-signal-bot -f ==="
