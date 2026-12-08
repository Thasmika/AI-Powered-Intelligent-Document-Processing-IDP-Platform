# Request: HTTPS for the EFL IDP driver link — `130.61.243.161.sslip.io`

**Server:** webhostvm (10.180.20.252, public IP 130.61.243.161)
**App folder:** `/u01/app3` (Docker, listening on port **8003**)
**Goal:** serve the IDP app at **`https://130.61.243.161.sslip.io`** with a free Let's Encrypt certificate.
**No DNS change is needed.** `sslip.io` is a public service: `130.61.243.161.sslip.io` already resolves to 130.61.243.161.

**Why:** drivers upload Proof of Delivery from their phones through a link.
- `http://130.61.243.161.sslip.io:8003/...`: iPhone Safari forces HTTPS and fails (*"couldn't establish a secure connection"*).
- `http://130.61.243.161:8003/...`: WhatsApp does not make IP links clickable.
- `https://130.61.243.161.sslip.io/...`: clickable everywhere and opens in every browser. ✅

**Impact on other sites:** none. The new Apache site only answers for the name `130.61.243.161.sslip.io`.
Port 8003 stays as it is, so the warehouse scanner PCs keep working.

> Right now, requests for `130.61.243.161.sslip.io` fall through to another site on this server
> (port 80 redirects to a `/login` page, and port 443 returns 403 with the `*.efl3plofc.com` certificate).
> The steps below give this name its own site.

---

## Step 1 — Apache site (sudo on webhostvm)

The config file is already on the server: `/u01/app3/deploy/https/apache-idp-driver.conf`

```bash
sudo a2enmod proxy proxy_http headers ssl
sudo cp /u01/app3/deploy/https/apache-idp-driver.conf /etc/apache2/sites-available/idp-sslip.conf
sudo a2ensite idp-sslip
sudo apache2ctl configtest          # must say "Syntax OK"
sudo systemctl reload apache2
```

## Step 2 — Free HTTPS certificate (certbot)

```bash
sudo apt-get install -y certbot python3-certbot-apache     # skip if certbot is already installed
sudo certbot --apache -d 130.61.243.161.sslip.io --redirect
```
Certbot gets the certificate, creates the HTTPS site (`idp-sslip-le-ssl.conf`) and redirects HTTP to HTTPS.
The certificate renews automatically (certbot timer).

Port 80 on 130.61.243.161 must reach this server for the certificate check. It already does, because Apache serves port 80.

## Step 3 — App setting + rebuild (only updates the link shown on the dashboard)

The link already works after Steps 1–2. This step only makes the dashboard's Driver POD page show the new address.

`/u01/app3/.env` should contain (already added):
```
PUBLIC_BASE_URL=https://130.61.243.161.sslip.io
```
Then:
```bash
cd /u01/app3
sudo docker compose up -d --build
```

## Step 4 — Test

```bash
curl -I https://130.61.243.161.sslip.io/health
# expect: HTTP/1.1 200 OK, and no certificate error

curl "https://130.61.243.161.sslip.io/api/v1/driver/check?k=<DRIVER_LINK_KEY>"
# expect: {"ok":true,"max_files":20,"max_file_mb":15}
```
Then open on an iPhone (Safari) and on an Android phone:
`https://130.61.243.161.sslip.io/driver?k=<DRIVER_LINK_KEY>`

Logs, if something fails: `/var/log/apache2/idp-sslip-error.log`, and `sudo certbot certificates`

## Undo (if needed)

```bash
sudo a2dissite idp-sslip idp-sslip-le-ssl
sudo systemctl reload apache2
```

---

**Note:** please ignore `setup_https.sh`, `Caddyfile` and `apache-idp-efl3plofc.conf` in the same folder.
They are not needed for this setup.

**The driver key in the test link is private. Please don't share it outside the setup.**
