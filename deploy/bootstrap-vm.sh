#!/usr/bin/env bash
# Idempotent setup script for an Ubuntu 24.04 ARM64 / x86_64 VM (e.g. Oracle Cloud Always Free).
set -euo pipefail

APP_DIR="/opt/hr-assistant"

echo "==> Installing Docker Engine & Compose plugin..."
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "==> Opening ports 80 and 443 in OS firewall (required on Oracle Cloud Ubuntu images)..."
if command -v iptables >/dev/null 2>&1; then
  sudo iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
  sudo iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
  if command -v netfilter-persistent >/dev/null 2>&1; then
    sudo netfilter-persistent save
  fi
fi

echo "==> Preparing $APP_DIR..."
sudo mkdir -p "$APP_DIR"
sudo chown "$USER":"$USER" "$APP_DIR"

echo "==> Done. Next:"
echo "  1. Copy deploy/ files + .env.prod into $APP_DIR"
echo "  2. Run: cd $APP_DIR && docker compose --env-file .env.prod up -d"
echo "  3. Load Horilla demo data once:"
echo "     docker compose --env-file .env.prod exec horilla python manage.py load_demo_data --no-input"
echo "     docker compose --env-file .env.prod exec horilla python manage.py shell -c \"from django.contrib.auth import get_user_model as g; [ (u.set_password('Horilla@Demo1'), u.save()) for u in g().objects.filter(username__in=['admin','michael.brown@horilla.com','emily.clark@horilla.com','christopher.miller@horilla.com','emma.lee@horilla.com']) ]\""
