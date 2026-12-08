# EFL Global IDP v1.1.0 — Multi-Warehouse Operator Quick-Start Guide

This guide covers the multi-warehouse release: the 7 warehouse Bat Servers, the 7 warehouse dashboard pages, monthly PDF reports, and the Folder Explorer.

---

## 1. What changed

| Area | Before (v1.0) | Now (v1.1.0) |
|---|---|---|
| Scanner upload | `POST /upload-scanner-pdf` (no origin) | `POST /upload-scanner-pdf?warehouse=Orugodawatta` |
| Database | No warehouse field | Indexed `warehouse` column. Old records are labelled **General** |
| Dashboard | One mixed table | Master Dashboard plus **7 warehouse pages** with 3D KPI cards, a month filter and a PDF report |
| Folder Explorer | Folder list only | Gate Pass search, warehouse and month boxes, document inventory grid, inline PDF viewer, single-PDF download |
| Company deep-link | `gatepass-viewer.html?{GP}` | **Unchanged.** `GET /api/v1/gatepass/{GP}` now also returns `warehouse` as an extra field |
| AI pipeline | — | **Unchanged** (`src/agents/` was not modified) |

---

## 2. Installing a warehouse Bat Server (once per warehouse PC)

| Page | Warehouse | Package folder | Terminal ID |
|:-:|---|---|---|
| 01 | Orugodawatta | `warehouse_setup_01_orugodawatta` | WH-01-ORU |
| 02 | Indiya | `warehouse_setup_02_indiya` | WH-02-IND |
| 03 | Peliyagoda | `warehouse_setup_03_peliyagoda` | WH-03-PEL |
| 04 | Kandana | `warehouse_setup_04_kandana` | WH-04-KAN |
| 05 | Katunayake | `warehouse_setup_05_katunayake` | WH-05-KAT |
| 06 | Batapotha | `warehouse_setup_06_batapotha` | WH-06-BAT |
| 07 | Ekala | `warehouse_setup_07_ekala` | WH-07-EKA |

1. Copy the **matching** package folder to the warehouse PC, for example `C:\EFL_IDP\warehouse_setup_01_orugodawatta`.
   > ⚠️ Use the right folder for each site. `WAREHOUSE_NAME` in `config.txt` decides which dashboard page the documents appear on.
2. Double-click **`INSTALL.bat`**. It checks Python, installs `requests` and `watchdog`, and creates `scanner_input`, `scanner_pending` and `scanner_uploaded`.
3. Choose where the scans come from:
   - **New PC:** set the Kodak scanner to save into the package's `scanner_input` folder.
   - **PC where another company's system already watches the scanner:** open `config.txt`, remove the `#` from a `WATCH_DIR=` line and paste that folder's full path. You can add one line per folder.
4. Double-click **`START_SCANNER.bat`**. The window title shows the warehouse name. Keep the window open; minimising it is fine.
5. Auto-start: right-click `START_SCANNER.bat` → *Create shortcut* → press `Win + R` → type `shell:startup` → move the shortcut into that folder.

**Replacing an old Bat Server** (`warehouse_setup`, `warehouse_setup2`, `warehouse_setup_india`): stop the old window, install the new package and start it. If the PC used `WATCH_DIR` lines, copy them into the new `config.txt`. Old servers keep working, but their scans are labelled **General** until they are replaced.

### Built-in reliability
- **Original files are never deleted.** New PDFs are copied to `scanner_pending`, so another system can still use the original.
- **Infinite retry.** If the internet drops, the upload is retried every 10 seconds.
- **Crash recovery.** After a reboot, anything left in `scanner_pending` or the watch folders is uploaded. A sweep also runs every 10 seconds.

---

## 3. Using the dashboard (`https://idp.efl3plofc.com`)

### Master Dashboard
- KPI cards for **all warehouses** in the selected month.
- **Warehouse Network** tiles show each site's scans, validated count and exceptions. Click a tile to open that warehouse's page.
- A combined grid with Warehouse, Month, Status and Search filters.

### Warehouse pages (sidebar → *Warehouse Pages* → 01–07)
- The month picker opens on the **current month** (Sri Lanka time). You can pick any of the last 12 months or **All Months**.
- 4 KPI cards: **Monthly Total Scans** (with month-over-month change), **Gate Passes Validated** (with success rate), **AI Processing Queue**, and **Exceptions Flagged**.
- The grid shows **only that warehouse's records**. Row actions:
  - 👁️ View the sequenced documents in a pop-up.
  - 🔗 Open the company deep-link viewer in a new tab.
  - 🔁 Reprocess a failed scan.
- **Download Monthly Report (PDF)** produces an audit PDF. It contains the EFL header, warehouse name and period, the KPI summary, the full document table, a SHA-256 verification hash and signature lines.

Direct links work as well, for example `/#/wh/katunayake` or `/#/explorer/721088`.

### Folder Explorer
1. Pick a **Warehouse** and **Month** to list every container folder in that scope.
2. Or type a **Gate Pass ID** (`721088` or `GP-721088`) and press **Enter**. Gate Pass search always checks every warehouse. If the folder belongs to another warehouse or month, an amber banner offers to switch or widen the filters.
3. The inventory grid lists `01_GatePass.pdf` first, then the supporting documents and `QR_Metadata.json`.
4. 👁️ opens a document in the side viewer, which has zoom, fit-to-width, print and open-in-new-tab buttons. 📥 downloads **that single PDF only**. Folders and ZIP archives can never be downloaded.

### AI chat bot: find a Gate Pass folder
Click 🤖 (bottom right) and type a request such as **"find this gatepass id folder 721088"**, **"open GP-721088"** or just **721088**. The assistant then:
1. Searches all 7 warehouses for that Gate Pass and replies with the container, warehouse, month, status and document count.
2. Opens the **Folder Explorer** at that folder, with the Warehouse and Month boxes set to match, and shows the **main PDF (01_GatePass.pdf)** in the viewer.
3. Minimises the chat window so the PDF is visible. Your conversation is kept, along with the **Open folder**, **Main PDF in new tab** and **Deep-link** buttons.

These lookups come straight from the IDP database, so they are exact and work even when no Groq API key is set. Other questions still go to the AI as before.

---

## 4. Administrator notes

- **Database migration is automatic.** On first start, the server adds the `warehouse` column (`ALTER TABLE … ADD COLUMN`) and its indexes, and labels existing rows **General**. No data is rewritten or lost. The migration is safe to run on every restart.
- **Month boundaries** use Sri Lanka time (UTC+05:30). To change the offset, set `REPORT_TZ_OFFSET_MINUTES` in `.env`.
- Tagged uploads are staged in `data/scanner_input/{warehouse}/`. Two warehouses can send the same Kodak file name (for example `2026-10-14.pdf`) at the same moment without overwriting each other.
- **New API endpoints** (all read-only and optional):
  - `GET /api/v1/warehouses`
  - `GET /api/v1/documents/stats?warehouse=&month=`
  - `GET /api/v1/warehouses/summary?month=`
  - `GET /api/v1/explorer/locate?gate_pass=&warehouse=&month=`
  - `GET /api/v1/documents/paginated` now also accepts `warehouse`, `month`, `status`, `q`, `has_folder` and `with_counts`.
- **Regression tests:** `python scripts/test_multi_warehouse.py` uses a temporary database, so your real data is never touched.
- **Rebuilding the 7 packages after changing the watcher:** `python scripts/generate_warehouse_packages.py`. Existing `config.txt` files are kept.
- **Rollback:** the pre-update files are in `backups/pre_v1.1.0_2026-10-14/`.

### Known limitation (existing AI pipeline behaviour, unchanged)
If a scan has no readable QR code, Layer 1 uses the **file name** as the Gate Pass number (for example `2026-10-14`). When several warehouses send unreadable scans with the same date-style file name, the pipeline files them into a single folder and record. To avoid this, ask the warehouses to use Kodak file names that include a unique counter, or make sure the QR code is readable.
