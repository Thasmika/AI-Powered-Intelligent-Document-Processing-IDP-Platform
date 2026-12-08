# Driver POD Upload — Implementation Plan

Container drivers open a link on their mobile phone and send POD (Proof of Delivery) papers to the EFL Global IDP system. An admin reviews each submission and approves or declines it. Approved PODs join the main POD storage. Declined PODs are kept in a separate section and are never linked.

---

## 1. Workflow

```
Driver (mobile)                      System                          Admin (dashboard)
─────────────────                    ──────                          ─────────────────
Open link /driver?k=xxxx
 ├─ 📷 Capture Photos       ──►  Merge photos/docs into one PDF
 └─ 📁 Upload Photos/Docs        Save in Driver POD › Pending
Fill name / mobile / vehicle     OCR pre-fills 4 POD fields   ──►  "Driver POD" page
Submit → reference number                                           View PDF, check fields
                                                                     ├─ ✅ Approve → main POD folder
                                                                     └─ ❌ Decline → Driver POD › Declined
```

---

## 2. Driver mobile page (no login)

- **Page:** `static/driver-pod.html`. Short link: `http://<server>/driver?k=<key>`
- **Two large buttons:**
  1. **📷 Capture Photos**: opens the phone camera directly. The driver can take several photos, one per page.
  2. **📁 Upload Photos / Documents**: picks images or PDFs from the gallery or files.
- Shows a thumbnail of each selected page. The driver can remove a page or add more.
- **Form fields:** Driver name, Mobile number, Vehicle / Container no, Gate Pass no (optional).
- Photos are compressed on the phone before upload, so uploads are faster on mobile data.
- Shows a progress bar during upload.
- **After a successful upload** the driver sees a confirmation screen:

  ```
  ┌──────────────────────────────────────┐
  │               ✅                     │
  │   POD documents successfully         │
  │   uploaded. Thank you!               │
  │                                      │
  │   Reference No:  DRV-20261128-0042   │
  │   Pages sent:    3                   │
  │   Time:          28 Nov 2026, 14:35  │
  │                                      │
  │   [ Upload another POD ]             │
  └──────────────────────────────────────┘
  ```
  - The screen appears **only after the server confirms** the files were saved, never before.
  - **Upload another POD** clears the screen so the driver can start a new submission.
- **If the upload fails** (no signal, file too large or similar), the driver sees a clear message such as "Upload failed. Please check your connection and try again." The selected photos stay on screen, so the driver can press **Try again** without taking them again.
- Remembers the driver's name and mobile number on that phone for next time.

### Driver access: upload only
- The link lets a driver do **only two things**: capture photos and upload documents. Nothing else.
- Drivers **have no user account** and **cannot log in** to the main IDP system.
- The driver page has **no menu and no link** to the dashboard, the login page or any other page.
- A driver **cannot see** any documents, including their own past uploads, other drivers' uploads, gate passes or PODs. After submitting, they see only the reference number.
- The link key works **only** for the two driver endpoints (`/driver/check`, `/driver/pod-upload`). It is not a login token, and every other API rejects it with `401 Unauthorized`.
- Only admin users, logged in to the main system, can view, approve or decline driver submissions.

### Security
- The link carries a **secret key** (`k`). Only people who were given the link can upload.
- The key is set with the `DRIVER_LINK_KEY` environment variable or generated automatically. The admin can **regenerate** it if the link leaks, which stops the old link working.
- Server-side limits:
  - Images (JPG/PNG) and PDF only
  - Maximum file size and file count per submission
  - A limit on uploads per phone/IP per hour

---

## 3. Backend

### New database table: `driver_pod_submissions`
| Column | Purpose |
|---|---|
| `id`, `reference_no` | Unique ID + the short reference shown to the driver |
| `status` | `PENDING` / `APPROVED` / `DECLINED` |
| `driver_name`, `driver_phone`, `vehicle_no`, `gate_pass_no` | Entered by the driver |
| `gdn_number`, `pod_gate_pass_no`, `pod_date`, `customer` | The 4 POD fields: pre-filled by OCR, the admin can correct them |
| `warehouse` | Chosen by the admin on approval |
| `folder_path`, `file_count` | Where the files are stored |
| `reviewed_by`, `reviewed_at`, `decline_reason` | The admin's decision |
| `pod_id` | Link to the main `pod_documents` record (approved only) |
| `created_at` | Time the driver submitted |

### New API: `src/api/driver_pod_routes.py`
| Method & path | Access | Purpose |
|---|---|---|
| `POST /api/v1/driver/pod-upload` | Public (link key) | Driver submits photos/documents |
| `GET  /api/v1/driver/check` | Public (link key) | Page checks the link is valid |
| `GET  /api/v1/driver-pods` | Logged-in | List with status tab, search and pagination |
| `GET  /api/v1/driver-pods/stats` | Logged-in | Pending / Approved / Declined counts |
| `GET  /api/v1/driver-pods/{id}/pdf` | Logged-in | View / download the PDF |
| `POST /api/v1/driver-pods/{id}/approve` | Admin | Approve, linking it to the main POD storage |
| `POST /api/v1/driver-pods/{id}/decline` | Admin | Decline, with a required reason |
| `GET  /api/v1/driver-pods/link` | Admin | Get the driver link |
| `POST /api/v1/driver-pods/link/regenerate` | Admin | Create a new link key |

### Processing (`src/agents/driver_pod_agent.py`)
- **On upload:** all photos and documents are merged into one `DRIVER_POD.pdf`, and the original files are kept. The existing POD OCR (`pod_agent.read_delivery_note`) runs **in the background** to pre-fill GDN, Gate Pass, Date and Customer, so the driver does not wait.
- **On approve:** the PDF is passed to the existing `pod_agent.pod_storage`. The POD then:
  - is saved in the main folder `pod_documents/YYYY/MM/DD/POD_<gatepass>/`
  - appears on the existing **POD Documents** page
  - is copied into the gate pass folder if that gate pass exists, which is the current behaviour.
- **On decline:** the files move to the Declined section only. No POD record is created and nothing is linked.

---

## 4. Folder structure: separate Driver POD section

```
data/driver_pod_documents/
├── Pending/YYYY/MM/DD/DRV_<ref>/      ← new driver submissions
├── Approved/YYYY/MM/DD/DRV_<ref>/     ← approved (also copied to main POD folder)
└── Declined/YYYY/MM/DD/DRV_<ref>/     ← declined, NEVER linked to main POD folder
        ├── DRIVER_POD.pdf             ← all pages merged
        ├── page_01.jpg, page_02.jpg…  ← original photos / files
        └── Submission.json            ← driver details, fields, decision
```

---

## 5. Admin page: "Driver POD"

- A new sidebar menu item next to **POD Documents**, with a pending count badge.
- **Tabs:** Pending / Approved / Declined, each with a count.
- **Search:** driver name, mobile, vehicle no, gate pass no, reference no.
- **Table:** Reference, Driver, Mobile, Vehicle, Gate Pass, Pages, Submitted, Status, View.
- **View** opens the PDF in the existing document viewer, showing:
  - an editable form for the 4 POD fields and a warehouse selector
  - **✅ Approve** and **❌ Decline** buttons. Decline asks for a reason. Both buttons are admin only.
- **Driver link box:** a copy button plus a **QR code** that can be printed and posted at warehouse gates for drivers to scan.

---

## 6. Files

| File | Change |
|---|---|
| `static/driver-pod.html` | **New**: driver mobile page |
| `src/api/driver_pod_routes.py` | **New**: API endpoints |
| `src/agents/driver_pod_agent.py` | **New**: merge to PDF, OCR, move between Pending/Approved/Declined |
| `src/database/models.py` | Add `DriverPodSubmission` table |
| `src/config.py` | `DRIVER_POD_DIR`, `DRIVER_LINK_KEY`, upload limits |
| `src/main.py` | Register router + `/driver` short link |
| `static/index.html`, `static/js/idp-dashboard.js` | "Driver POD" admin page |

The existing gate pass flow, scanner upload flow and POD Documents page are **not changed**.

---

## 7. Open questions

1. Should driver name and mobile number be **required** or optional?
2. If a POD is declined by mistake, may the admin **approve it later**? Proposed: yes. An approved POD stays final; to remove it, the admin deletes it from the POD Documents page.
3. Drivers open the link from outside the company. Does the server have a **public URL / internet access**, or is it reachable only inside the company network?

---

## 8. Testing

- Upload from Android (Chrome) and iPhone (Safari): camera capture, gallery images and a PDF
- A wrong or missing link key is rejected; oversized or wrong-type files are rejected
- After an upload the driver sees "POD documents successfully uploaded. Thank you!" with the reference number. A failed upload shows an error and keeps the photos for retry.
- The driver link key cannot open any other API or page (dashboard, PODs, gate passes): it returns `401`
- Approve: the POD appears on the POD Documents page and in the gate pass folder when one exists
- Decline: files appear only in `Declined/` with no POD record
- Regenerating the link key stops the old link working
