# Server update – move to https://idp.efl3plofc.com (2026-12-07)

Server: webhostvm, app folder `/u01/app3` (Docker).

## 1. Copy the changed files to the server

From the project folder on this PC (replace `USER` with your server login):

```
scp static/driver-pod.html static/embed-explorer.html USER@130.61.243.161:/u01/app3/static/
scp src/config.py USER@130.61.243.161:/u01/app3/src/
scp src/api/external_routes.py USER@130.61.243.161:/u01/app3/src/api/
```

(Or upload the same 4 files with WinSCP/FileZilla to the same folders.)

- `driver-pod.html` – page renamed "EFL - Driver POD Upload" (+ WhatsApp preview title)
- `embed-explorer.html` – was calling the old dead IP; now calls https://idp.efl3plofc.com
- `external_routes.py` – External API links (`document_url`, `details_url`) now always start
  with https://idp.efl3plofc.com instead of possibly http://

## 2. Set the public address and rebuild

On the server:

```
cd /u01/app3
grep -q '^PUBLIC_BASE_URL=' .env \
  && sudo sed -i 's#^PUBLIC_BASE_URL=.*#PUBLIC_BASE_URL=https://idp.efl3plofc.com#' .env \
  || echo 'PUBLIC_BASE_URL=https://idp.efl3plofc.com' | sudo tee -a .env
grep PUBLIC_BASE_URL .env
sudo docker compose up -d --build
```

## 3. Turn on live dashboard updates (Apache WebSocket)

On the server, edit the idp site file (`/etc/apache2/sites-available/idp-efl3plofc.conf`)
and add these two lines **above** the `ProxyPass / http://127.0.0.1:8003/` line:

```
    ProxyPass        /api/v1/ws ws://127.0.0.1:8003/api/v1/ws
    ProxyPassReverse /api/v1/ws ws://127.0.0.1:8003/api/v1/ws
```

Then:

```
sudo a2enmod proxy_wstunnel
sudo apache2ctl configtest
sudo systemctl reload apache2
```

(Full reference file: `deploy/https/apache-idp-efl3plofc.conf`.)

## 4. Check

- https://idp.efl3plofc.com/api/v1/ping → `{"status":"ok",...}`
- https://idp.efl3plofc.com/driver?k=<DRIVER_LINK_KEY> → page title "EFL - Driver POD Upload"
- Admin → Driver PODs → the link shown starts with `https://idp.efl3plofc.com/driver?k=`
- Dashboard: scan a document and it appears without pressing refresh.
- https://idp.efl3plofc.com/embed-explorer.html loads gatepasses (no "cannot connect").
- External API: `document_url` in the JSON starts with `https://idp.efl3plofc.com`.

## 5. Warehouse bat servers (each PC)

1. Close the running scanner window.
2. Copy the new `config.txt`, `scanner_watcher.py` and `.bat` files from that warehouse's
   `warehouse_setup_0X_...` folder. **Keep** `scanner_pending`, `scanner_failed`, `scanner_uploaded`.
3. Run `START_SCANNER.bat` – it must show `Server : https://idp.efl3plofc.com`.
