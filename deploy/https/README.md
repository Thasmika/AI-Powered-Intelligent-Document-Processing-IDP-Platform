# HTTPS for the driver link (Safari / iPhone fix)

**Why:** iPhone Safari upgrades links that use a domain name, such as `http://130.61.243.161.sslip.io:8003/...`, to `https://`.
The app on port 8003 only speaks plain HTTP, so Safari shows *"couldn't establish a secure connection"*.

**Fix:** serve `https://130.61.243.161.sslip.io` and pass the traffic to the app on port 8003.
Port 8003 stays as it is, so scanner PCs and the dashboard keep working.

## webhostvm (shared server, Apache already on 80/443) — use THIS

Needs sudo. Run on the server:

```bash
# 1. Apache proxy modules (safe if already enabled)
sudo a2enmod proxy proxy_http headers ssl

# 2. Add the site (only matches 130.61.243.161.sslip.io — other sites untouched)
sudo cp /u01/app3/deploy/https/apache-idp-driver.conf /etc/apache2/sites-available/idp-sslip.conf
sudo a2ensite idp-sslip
sudo apache2ctl configtest && sudo systemctl reload apache2

# 3. Free Let's Encrypt certificate + HTTPS site (certbot creates and enables it)
sudo apt-get install -y certbot python3-certbot-apache    # if certbot is not installed
sudo certbot --apache -d 130.61.243.161.sslip.io --redirect

# 4. Restart the IDP app so it reads PUBLIC_BASE_URL from .env
cd /u01/app3 && sudo docker compose up -d --build
```

Port 80 and 443 on the public IP 130.61.243.161 must reach this VM (they already do if
other sites on this server use HTTPS).

Test on an iPhone: `https://130.61.243.161.sslip.io/driver?k=<DRIVER_LINK_KEY>`

Logs: `/var/log/apache2/idp-sslip-error.log`

## Fresh server with nothing on 80/443

`sudo bash setup_https.sh` installs Caddy with `Caddyfile`. It refuses to run if 80/443 are in use.
