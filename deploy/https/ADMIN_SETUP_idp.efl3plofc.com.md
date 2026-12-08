# Request: HTTPS address for the EFL IDP app — `idp.efl3plofc.com`

**Server:** webhostvm (10.180.20.252, public IP 130.61.243.161)
**App folder:** `/u01/app3` (Docker, listening on port **8003**)
**Goal:** serve the IDP app at **`https://idp.efl3plofc.com`**, using the existing `*.efl3plofc.com` wildcard certificate.

**Why:** drivers upload Proof of Delivery from their phones through a link. The current link is
`http://130.61.243.161.sslip.io:8003/...`. iPhone Safari automatically switches domain links to HTTPS and
fails with *"couldn't establish a secure connection"*. An IP-only link works in Safari, but WhatsApp
does not make it clickable. A normal HTTPS link on the company domain fixes both.

**Impact on other sites:** none. The new Apache site only answers for the name `idp.efl3plofc.com`.
Port 8003 stays as it is, so the warehouse scanner PCs keep working.

---

## Step 1 — DNS record (whoever manages the efl3plofc.com domain)

| Type | Name | Value | TTL |
|---|---|---|---|
| A | `idp` | `130.61.243.161` | default |

Check:
```bash
nslookup idp.efl3plofc.com      # should return 130.61.243.161
```

## Step 2 — Apache site (sudo on webhostvm)

The config file is already on the server:
`/u01/app3/deploy/https/apache-idp-efl3plofc.conf`

**2a. Set the certificate paths.** Open the file and replace the `/PATH/TO/...` lines with the same
`SSLCertificateFile` / `SSLCertificateKeyFile` (and chain file, if used) that the other
`*.efl3plofc.com` sites use. To see them:
```bash
grep -rh "ServerName\|SSLCertificate" /etc/apache2/sites-enabled/
```

**2b. Enable the site:**
```bash
sudo a2enmod proxy proxy_http headers ssl
sudo cp /u01/app3/deploy/https/apache-idp-efl3plofc.conf /etc/apache2/sites-available/idp-efl3plofc.conf
sudo a2ensite idp-efl3plofc
sudo apache2ctl configtest          # must say "Syntax OK"
sudo systemctl reload apache2
```

What the site does:
- `http://idp.efl3plofc.com` → redirects to HTTPS
- `https://idp.efl3plofc.com` → passes traffic to `http://127.0.0.1:8003` (the IDP container)
- Upload size is not limited by Apache, and the timeout is 10 minutes (drivers upload several photos)

## Step 3 — App setting + rebuild (only updates the link shown on the dashboard)

The link already works after Steps 1–2. This step only makes the dashboard's Driver POD page display the new address.

In `/u01/app3/.env` set (replace the existing `PUBLIC_BASE_URL` line):
```
PUBLIC_BASE_URL=https://idp.efl3plofc.com
```
Then:
```bash
cd /u01/app3
sudo docker compose up -d --build
```

## Step 4 — Test

```bash
curl -I https://idp.efl3plofc.com/health
# expect: HTTP/1.1 200 OK, and no certificate error

curl https://idp.efl3plofc.com/api/v1/driver/check?k=<DRIVER_LINK_KEY>
# expect: {"ok":true,"max_files":20,"max_file_mb":15}
```
Then open on an iPhone (Safari) and on an Android phone:
`https://idp.efl3plofc.com/driver?k=<DRIVER_LINK_KEY>`

Logs, if something fails: `/var/log/apache2/idp-efl3plofc-error.log`

## Undo (if needed)

```bash
sudo a2dissite idp-efl3plofc
sudo systemctl reload apache2
```

---

**Note:** please ignore `setup_https.sh`, `Caddyfile` and `apache-idp-driver.conf` in the same folder.
They were for the sslip.io address and are not needed for this setup.
`setup_https.sh` refuses to run on this server anyway, because Apache already uses ports 80/443.

**The driver key in the test link is private. Please don't share it outside the setup.**
