#!/bin/bash
# Turns on live dashboard updates (WebSocket) for https://idp.efl3plofc.com
# Run on webhostvm:  sudo bash enable_websocket.sh
# Safe: backs up the site file, tests the config, and restores the backup if the test fails.
set -e

WS1='    ProxyPass        /api/v1/ws ws://127.0.0.1:8003/api/v1/ws'
WS2='    ProxyPassReverse /api/v1/ws ws://127.0.0.1:8003/api/v1/ws'

if [ -d /etc/apache2 ]; then
  ROOT=/etc/apache2; SVC=apache2; TEST="apache2ctl configtest"
else
  ROOT=/etc/httpd;   SVC=httpd;   TEST="apachectl configtest"
fi

# Find the file holding the 443 VirtualHost for idp.efl3plofc.com
CONF=$(grep -rlE "ServerName\s+idp\.efl3plofc\.com" "$ROOT" 2>/dev/null \
       | xargs -r grep -l "443" | grep -v '\.bak' | head -1)
[ -z "$CONF" ] && { echo "ERROR: no Apache file with ServerName idp.efl3plofc.com found in $ROOT"; exit 1; }
echo "Site file: $CONF"

if grep -q "/api/v1/ws" "$CONF"; then
  echo "WebSocket lines already present - skipping edit."
else
  BAK="$CONF.bak.$(date +%Y%m%d%H%M%S)"
  cp "$CONF" "$BAK"; echo "Backup:    $BAK"
  # Insert the two lines just above the first 'ProxyPass / http://127.0.0.1:8003/' line
  awk -v a="$WS1" -v b="$WS2" '
    !done && $1=="ProxyPass" && $2=="/" && $3 ~ /127\.0\.0\.1:8003/ { print a; print b; done=1 }
    { print }
    END { if (!done) exit 3 }' "$BAK" > "$CONF" || {
      cp "$BAK" "$CONF"; echo "ERROR: could not find 'ProxyPass / http://127.0.0.1:8003/' in $CONF - nothing changed."; exit 1; }
fi

# Enable the WebSocket proxy module
if [ "$SVC" = apache2 ]; then
  a2enmod proxy proxy_http proxy_wstunnel >/dev/null
else
  if ! httpd -M 2>/dev/null | grep -q proxy_wstunnel; then
    echo 'LoadModule proxy_wstunnel_module modules/mod_proxy_wstunnel.so' > /etc/httpd/conf.modules.d/01-wstunnel.conf
  fi
fi

if $TEST; then
  systemctl reload "$SVC"
  echo; echo "DONE - Apache reloaded. Live dashboard updates should now work."
else
  [ -n "$BAK" ] && cp "$BAK" "$CONF"
  echo "ERROR: config test failed - original file restored, Apache NOT reloaded."; exit 1
fi
