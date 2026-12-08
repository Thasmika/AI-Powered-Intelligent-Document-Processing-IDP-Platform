#!/usr/bin/env bash
# One-time HTTPS setup on the Oracle Cloud server (Ubuntu or Oracle Linux).
# Run as:  sudo bash deploy/https/setup_https.sh
set -euo pipefail

# Safety: do NOT use this script on a server where another web server already owns 80/443.
if ss -tln | grep -qE ':(80|443)\s'; then
  echo "Ports 80/443 are already in use (Apache/nginx/other). Do not install Caddy here."
  echo "Use the Apache steps in README.md (apache-idp-driver.conf) instead."
  exit 1
fi
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "== 1. Install Caddy"
if ! command -v caddy >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update
    apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl gnupg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update && apt-get install -y caddy
  else
    dnf install -y 'dnf-command(copr)' && dnf copr enable -y @caddy/caddy && dnf install -y caddy
  fi
fi

echo "== 2. Open ports 80 and 443 in the server's own firewall"
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-service=http --add-service=https && firewall-cmd --reload
fi
if command -v iptables >/dev/null 2>&1; then
  for p in 80 443; do
    iptables -C INPUT -p tcp --dport $p -j ACCEPT 2>/dev/null || iptables -I INPUT 5 -p tcp --dport $p -j ACCEPT
  done
  command -v netfilter-persistent >/dev/null 2>&1 && netfilter-persistent save || true
fi
# SELinux (Oracle Linux): allow Caddy to connect to the app
command -v setsebool >/dev/null 2>&1 && setsebool -P httpd_can_network_connect 1 || true

echo "== 3. Install the Caddyfile and start Caddy"
cp "$HERE/Caddyfile" /etc/caddy/Caddyfile
systemctl enable caddy
systemctl restart caddy
sleep 5
systemctl --no-pager status caddy | head -15
echo
echo "Done. Test from a phone:  https://130.61.243.161.sslip.io/driver?k=<KEY>"
echo "If it does not open, check the OCI Security List allows TCP 80 and 443 (see README)."
