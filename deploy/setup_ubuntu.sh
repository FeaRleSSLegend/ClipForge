#!/usr/bin/env bash
# ClipForge server setup for Ubuntu 22.04 / 24.04 (EC2). Run from the clipforge folder:
#   sudo bash deploy/setup_ubuntu.sh your-domain.com      (or leave the domain out to use <ip>.sslip.io)
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER="${SUDO_USER:-ubuntu}"
DOMAIN="${1:-}"

echo "==> System packages"
apt-get update -y
apt-get install -y python3-venv python3-pip ffmpeg fonts-dejavu-core curl debian-keyring debian-archive-keyring apt-transport-https unzip
# Deno: yt-dlp needs a JavaScript runtime for YouTube
if ! command -v deno >/dev/null; then
  curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh -s -- -y
fi

echo "==> Python packages"
sudo -u "$APP_USER" python3 -m venv "$APP_DIR/.venv"
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install --upgrade pip wheel
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" mediapipe
GPU=0
if command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1; then
  GPU=1
  echo "==> NVIDIA GPU found: installing CUDA libraries for faster-whisper"
  sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install "nvidia-cublas-cu12" "nvidia-cudnn-cu12==9.*"
fi
SITE="$("$APP_DIR/.venv/bin/python" -c 'import site;print(site.getsitepackages()[0])')"
LDP=""
[ "$GPU" = 1 ] && LDP="$SITE/nvidia/cublas/lib:$SITE/nvidia/cudnn/lib"

echo "==> Workspace"
mkdir -p "$APP_DIR/workspace"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR/workspace"
if [ ! -f "$APP_DIR/workspace/config.json" ]; then
  # GPU: the accurate model is fast enough.  CPU: 'base' keeps a 20-minute video to a few minutes.
  MODEL=$([ "$GPU" = 1 ] && echo "small" || echo "base")
  echo "{\"whisper_model\": \"$MODEL\"}" > "$APP_DIR/workspace/config.json"
  chown "$APP_USER":"$APP_USER" "$APP_DIR/workspace/config.json"
fi

echo "==> Service"
cat > /etc/systemd/system/clipforge.service <<UNIT
[Unit]
Description=ClipForge
After=network-online.target

[Service]
User=$APP_USER
WorkingDirectory=$APP_DIR
Environment=CLIPFORGE_MODE=hosted
Environment=CLIPFORGE_HOST=127.0.0.1
Environment=CLIPFORGE_PORT=8765
Environment=PATH=/usr/local/bin:/usr/bin:/bin
Environment=LD_LIBRARY_PATH=$LDP
ExecStart=$APP_DIR/.venv/bin/python server.py --no-browser
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now clipforge

echo "==> HTTPS (Caddy)"
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y && apt-get install -y caddy
fi
if [ -z "$DOMAIN" ]; then
  IP="$(curl -s https://checkip.amazonaws.com)"
  DOMAIN="${IP//./-}.sslip.io"
fi
sed "s/{DOMAIN}/$DOMAIN/" "$APP_DIR/deploy/Caddyfile" > /etc/caddy/Caddyfile
systemctl reload caddy || systemctl restart caddy

echo
echo "ClipForge is up:  https://$DOMAIN"
echo "Open it and create the first account straight away: the first account becomes the admin."
