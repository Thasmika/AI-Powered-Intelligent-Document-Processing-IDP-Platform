# EFL Global IDP — Dual Bat Server Setup Guide (Orugodawatta Logistics Hub)

This guide explains how to set up the **Dual System Scanner Watcher** on the **Orugodawatta Logistics Hub** warehouse laptop (`warehouse_setup_01_orugodawatta`). 

> ℹ️ **Note:** This dual-folder setup is **exclusive to Orugodawatta**. All other warehouses (Indiya, Peliyagoda, Kandana, Katunayake, Batapotha, Ekala) are normal single-folder setups (`scanner_input`).

At Orugodawatta, the Kodak scanner saves output into **two separate folders** (and/or another company's system is already monitoring the scanner output). Our dual-system approach ensures our Bat Server monitors both folders simultaneously, copying files safely without stealing or deleting files from the other system.

---

## 📂 Understanding the Architecture

To avoid conflicts with another system, our IDP system uses a "Copy-and-Wait" approach across both folders:

1. **Dual Watch Folders (`Folder 1` & `Folder 2`)**: The Kodak scanner saves PDFs into either of the two output folders.
2. **`scanner_pending/`**: Instead of instantly moving or deleting the file, our script immediately makes a **copy** of the PDF into this folder. **The original file is left in the source folder completely untouched (never deleted)** so the other company's system can still process and move it whenever it is ready.
3. **`scanner_uploaded/`**: After successfully uploading the file to our cloud server from the pending folder (tagged with `warehouse=Orugodawatta`), the copy is moved here as a backup.

### ⚙️ Key System Features
* **Zero Deletion:** Our system acts purely as a "reader". It will never delete the original PDF.
* **Simultaneous Dual-Folder Monitoring:** A single watcher instance monitors both output folders at the same time.
* **10-Second Auto-Update System:** In addition to instant watchdog events, the script runs a continuous background sweep every 10 seconds.
* **Automatic Cloud Tagging:** All scans from both folders appear directly on **Page 01: Orugodawatta Logistics Hub** on the IDP dashboard.

---

## 🛠️ Step-by-Step Installation for Orugodawatta

### Step 1: Transfer the Setup Folder
1. Locate the **`warehouse_setup_01_orugodawatta`** folder in the main IDP project directory.
2. Copy the entire `warehouse_setup_01_orugodawatta` folder to the Orugodawatta warehouse laptop (e.g., place it at `C:\EFL_IDP\warehouse_setup_01_orugodawatta`).

### Step 2: Run the Installer
1. Open the copied `warehouse_setup_01_orugodawatta` folder on the laptop.
2. Double-click **`INSTALL.bat`**.
3. This script will automatically:
   - Verify Python and install required packages (`requests`, `watchdog`).
   - Create the folders: `scanner_input_1`, `scanner_input_2`, `scanner_pending`, and `scanner_uploaded`.
4. Wait for the window to say "Setup Complete! Warehouse = Orugodawatta" and press any key to close.

### Step 3: Link the 2 Scanner Folders
1. Open the `warehouse_setup_01_orugodawatta` folder.
2. Open **`config.txt`** in Notepad.
3. **If using default local folders:** Keep the defaults:
   ```ini
   WATCH_DIR=scanner_input_1
   WATCH_DIR=scanner_input_2
   ```
4. **If the Kodak scanner saves to existing folders on the PC (e.g. from the other company):** Replace the paths with the full Windows paths of the 2 folders:
   ```ini
   WATCH_DIR=C:\Your\First\Scanner\Folder
   WATCH_DIR=C:\Your\Second\Scanner\Folder
   ```
5. Save and close `config.txt`.

### Step 4: Start the Watcher
1. Inside `warehouse_setup_01_orugodawatta`, double-click **`START_SCANNER.bat`**.
2. A console window will open displaying:
   ```
   ============================================================
     EFL Global IDP - Warehouse Bat Server v1.1.0
     Page 01: Orugodawatta Logistics Hub (Dual System - 2 Folders)
     Terminal ID: WH-01-ORU
   ============================================================
   Watching 2 scanner folders for scanned documents (Dual System Mode)...
   ```
3. **DO NOT CLOSE THIS WINDOW.** You can minimise it; it must remain running in the background.

### Step 5: Auto-Run on Boot (Recommended)
1. Right-click **`START_SCANNER.bat`** and select **"Create shortcut"**.
2. Press **`Win + R`** on your keyboard, type **`shell:startup`**, and press Enter.
3. Drag and drop the **shortcut** into this Startup folder.

---

## 💡 Troubleshooting

* **Files are not uploading:** Check the terminal window for `START_SCANNER.bat`. If it says "Server not reachable", verify network connectivity. It will retry automatically every 10 seconds.
* **Verifying 2 folders are being watched:** When `START_SCANNER.bat` launches, it prints:
  `[Watcher] 👁️  [Orugodawatta] Now watching 2 folder(s) for new scans...`
* **Checking Backups:** Uploaded files can always be found in `scanner_uploaded\`.
