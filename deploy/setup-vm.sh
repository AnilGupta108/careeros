#!/usr/bin/env bash
# Run once on a fresh Ubuntu Oracle Always Free VM, from the repo root:  bash deploy/setup-vm.sh
set -euo pipefail
sudo apt-get update -y
sudo apt-get install -y docker.io docker-compose-v2 sqlite3 cron
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
# Oracle images ship iptables rules that block 80/443; open them.
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y iptables-persistent && sudo netfilter-persistent save
[ -f deploy/.env ] || { cp deploy/env.example deploy/.env; echo "Edit deploy/.env (set DOMAIN) then run deploy/deploy.sh"; }
( crontab -l 2>/dev/null | grep -v backup.sh; echo "15 3 * * * cd $(pwd) && sg docker -c 'bash deploy/backup.sh' >> backup.log 2>&1" ) | crontab -
echo "Done. Log out/in once so the docker group applies. Also open ports 80/443 in the Oracle VCN security list."
