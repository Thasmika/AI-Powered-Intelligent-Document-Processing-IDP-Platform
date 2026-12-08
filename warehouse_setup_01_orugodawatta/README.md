# EFL Global IDP — Bat Server: Orugodawatta Logistics Hub

| | |
|---|---|
| Dashboard page | **Page 01 — Orugodawatta Logistics Hub** |
| Warehouse tag  | `WAREHOUSE_NAME=Orugodawatta` |
| Terminal ID    | `WH-01-ORU` |
| Server         | `https://idp.efl3plofc.com` |
| Monitored Folders | **Dual Folders** (e.g. `scanner_input_1` and `scanner_input_2`) |

## Dual Bat Server Concept (Orugodawatta Only)
At the Orugodawatta warehouse, the Kodak scanner saves to **two folders**. This Bat Server package uses the **Dual System Concept**:
* **Simultaneous Multi-Folder Monitoring:** Watches both scanner output folders concurrently.
* **Zero Deletion / Dual-System Safety:** When a new scan appears, the file is **copied** to `scanner_pending\`. The original scan is left completely untouched in its source folder, ensuring another company's software running on the PC is never disrupted.
* **Cloud Sync with Warehouse Tagging:** Scans from both folders are uploaded to the IDP cloud and automatically tagged as `Orugodawatta`, appearing under **Page 01: Orugodawatta Logistics Hub**.

## Install (once)
1. Copy this whole folder to the warehouse PC (e.g. `C:\EFL_IDP\warehouse_setup_01_orugodawatta`).
2. Double-click **INSTALL.bat** (installs `requests` + `watchdog`, creates the scanner folders).
3. **Connect the 2 Folders:**
   * **If using local folders inside this package:** The system defaults to watching `scanner_input_1` and `scanner_input_2`.
   * **If the scanner outputs to external folders:** Open `config.txt` and set your two full Windows paths:
     ```ini
     WATCH_DIR=C:\Your\First\Scanner\Folder
     WATCH_DIR=C:\Your\Second\Scanner\Folder
     ```

## Run & Daily Operations
* **To start manually:** Double-click `START_SCANNER.bat` and leave the window open (minimise is fine).

## How to Setup Daily Auto-Start (Runs automatically every morning)

### Option 1: 1-Click Auto-Start (Recommended)
1. Double-click **`ENABLE_AUTO_START.bat`**.
2. That's it! Every time Windows starts up or a user logs in, `START_SCANNER.bat` will start automatically minimised in the background.
3. *(To remove later, simply double-click `DISABLE_AUTO_START.bat`)*.

### Option 2: Manual Windows Startup Folder
1. Press `Win + R` on your keyboard to open the Run box.
2. Type `shell:startup` and press **Enter**. (This opens your Windows Startup folder).
3. Right-click on `START_SCANNER.bat` in this folder, choose **Show more options** → **Create shortcut**.
4. Cut/Paste the shortcut into the **Startup** folder.
5. *(Optional)*: Right-click the shortcut in Startup → **Properties** → set **Run** to **Minimized** → click **OK**.

### Option 3: Windows Task Scheduler (For PCs that stay ON 24/7 or specific daily time)
If the PC is never restarted and you want the server to start at a set time every day (e.g., 07:00 AM):
1. Press `Win + R`, type `taskschd.msc`, and press **Enter**.
2. In the right panel, click **Create Basic Task...**
3. Name it: `EFL IDP Orugodawatta Bat Server`
4. Trigger: Select **Daily** and choose your desired start time (e.g., `07:00 AM`).
5. Action: Select **Start a program**.
6. Program/script: Browse to `START_SCANNER.bat`.
7. **Start in (optional):** Enter the folder path where the batch file is located (e.g. `C:\EFL_IDP\warehouse_setup_01_orugodawatta`). *(Crucial for Python to find config.txt)*.
8. Click **Finish**.
