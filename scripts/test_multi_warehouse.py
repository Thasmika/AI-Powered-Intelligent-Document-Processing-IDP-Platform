"""
v1.1.0 Multi-Warehouse regression tests (Stage 4).

Runs against a throw-away SQLite DB and temp data folders — your real
efl_idp.db and data/ are never touched.

    python scripts/test_multi_warehouse.py
"""
import os
import sys
import json
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="idp_mw_test_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'test.db').as_posix()}"
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from src.config import settings  # noqa: E402
settings.SCANNER_INPUT_DIR = TMP / "scanner_input"
settings.EFL_DOCUMENTS_DIR = TMP / "efl_documents"
settings.SCANNER_INPUT_DIR.mkdir(parents=True)
settings.EFL_DOCUMENTS_DIR.mkdir(parents=True)

from fastapi.testclient import TestClient  # noqa: E402
import src.main  # noqa: E402
from src.api import routes  # noqa: E402
from src.database.session import SessionLocal  # noqa: E402
from src.database.models import DocumentProcess  # noqa: E402

client = TestClient(src.main.app)
T = {"token": "dummy-jwt-token"}
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if not cond and detail else ""))


def seed(gp, wh, month, status="VALID", files=("01_GatePass.pdf", "02_Invoice.pdf")):
    y, m = map(int, month.split("-"))
    fp = f"{y}/{m:02d}/10/{gp}"
    d = settings.EFL_DOCUMENTS_DIR / fp
    d.mkdir(parents=True, exist_ok=True)
    for f in files:
        (d / f).write_bytes(b"%PDF-1.4\n% test\n")
    (d / "QR_Metadata.json").write_text(json.dumps({"gate_pass_no": gp, "container_no": f"CONT{gp}"}))
    db = SessionLocal()
    db.add(DocumentProcess(id=gp, gate_pass_no=gp, container_no=f"CONT{gp}", status=status, warehouse=wh,
                           folder_path=fp, extracted_data={"source_folder": f"scan_{gp}"},
                           created_at=datetime(y, m, 10, 6, 0)))
    db.commit(); db.close()


def main():
    print(f"Temp workspace: {TMP}")
    seed("800001", "Orugodawatta", "2026-10")
    seed("800002", "Orugodawatta", "2026-09")
    seed("800003", "Katunayake", "2026-10", status="WARNING")
    seed("800004", "General", "2026-10")
    seed("800005", "Ekala", "2026-10", files=("02_Invoice.pdf", "01_GatePass.pdf", "03_PackingList.pdf"))

    print("\n1. Database isolation & month filtering")
    r = client.get("/api/v1/documents/paginated", params={**T, "warehouse": "Orugodawatta", "month": "2026-10"}).json()
    check("warehouse+month returns only that warehouse/month", [d["id"] for d in r["documents"]] == ["800001"], r)
    r = client.get("/api/v1/documents/paginated", params={**T, "warehouse": "orugodawatta", "month": "ALL"}).json()
    check("slug filter + ALL months", r["total"] == 2, r["total"])
    r = client.get("/api/v1/documents/paginated", params=T).json()
    check("no params = all records (backward compatible)", r["total"] == 5, r["total"])
    r = client.get("/api/v1/documents/paginated", params={**T, "status": "ERROR"}).json()
    check("status group ERROR includes WARNING", [d["id"] for d in r["documents"]] == ["800003"], r)
    r = client.get("/api/v1/documents/paginated", params={**T, "month": "2026-13"})
    check("invalid month rejected with 400", r.status_code == 400, r.status_code)
    s = client.get("/api/v1/documents/stats", params={**T, "warehouse": "Orugodawatta", "month": "2026-10"}).json()
    check("stats KPIs + MoM", s["total"] == 1 and s["previous_total"] == 1 and s["mom_change_pct"] == 0.0, s)
    summ = client.get("/api/v1/warehouses/summary", params={**T, "month": "2026-10"}).json()
    by = {w["name"]: w["total"] for w in summ["warehouses"]}
    check("summary per warehouse", by["Orugodawatta"] == 1 and by["Katunayake"] == 1 and summ["general"]["total"] == 1, by)
    check("GET /warehouses lists 7", len(client.get("/api/v1/warehouses").json()["warehouses"]) == 7)

    print("\n2. Upload tagging (Bat Server simulation)")
    # Patch the heavy AI pipeline so the test is fast and deterministic
    class _FakeWorkflow:
        def invoke(self, state):
            return {**state, "gate_pass_no": "UNKNOWN", "validation_status": "WARNING",
                    "error_message": "test: no QR", "qr_payload": None}
    routes.workflow_app = _FakeWorkflow()
    for wh in ["Indiya", "Peliyagoda"]:
        res = client.post("/api/v1/upload-scanner-pdf", params={**T, "warehouse": wh},
                          files={"file": ("2026-10-14.pdf", b"%PDF-1.4 x", "application/pdf")})
        check(f"upload tagged {wh}", res.status_code == 200 and res.json()["warehouse"] == wh, res.text)
    ids = {d["id"]: d["warehouse"] for d in client.get("/api/v1/documents/paginated", params={**T, "limit": 100}).json()["documents"]}
    check("same Kodak filename from 2 warehouses -> 2 separate records",
          ids.get("indiya__2026-10-14") == "Indiya" and ids.get("peliyagoda__2026-10-14") == "Peliyagoda", ids)
    check("per-warehouse intake folders", (settings.SCANNER_INPUT_DIR / "indiya" / "2026-10-14.pdf").exists()
          and (settings.SCANNER_INPUT_DIR / "peliyagoda" / "2026-10-14.pdf").exists())
    res = client.post("/api/v1/upload-scanner-pdf", params=T, files={"file": ("legacy.pdf", b"%PDF-1.4 x", "application/pdf")})
    check("legacy upload (no warehouse) still works -> General", res.status_code == 200 and res.json()["warehouse"] == "General", res.text)
    res = client.post("/api/v1/scanner-pdfs/2026-10-14.pdf/reprocess", params={**T, "warehouse": "Indiya"})
    check("reprocess keeps warehouse", res.status_code == 200 and res.json()["warehouse"] == "Indiya", res.text)

    print("\n3. Folder Explorer")
    r = client.get("/api/v1/explorer/locate", params={**T, "gate_pass": "GP-800005"}).json()
    check("GP- prefix accepted", r["found"] and r["folder_key"] == "800005", r)
    check("01_GatePass.pdf sequenced first", r["files"][0]["name"] == "01_GatePass.pdf" and r["main_pdf"] == "01_GatePass.pdf", r["files"])
    check("metadata file listed last", r["files"][-1]["name"] == "QR_Metadata.json")
    r = client.get("/api/v1/explorer/locate", params={**T, "gate_pass": "800005", "warehouse": "Kandana", "month": "2026-10"}).json()
    check("out-of-scope flagged (global search still finds it)", r["in_scope"] is False and "Ekala" in r["scope_message"], r)
    check("unknown GP -> 404", client.get("/api/v1/explorer/locate", params={**T, "gate_pass": "999999"}).status_code == 404)

    print("\n4. Single-PDF download rule & security")
    res = client.get("/api/v1/documents/800005/files/01_GatePass.pdf", params={**T, "download": "true"})
    check("single PDF download", res.status_code == 200 and "attachment" in res.headers["content-disposition"])
    check("non-PDF blocked", client.get("/api/v1/documents/800005/files/QR_Metadata.json", params=T).status_code == 400)
    check("path traversal blocked", client.get("/api/v1/documents/800005/files/..%5C..%5Ctest.db", params=T).status_code in (400, 404))
    res = client.post("/api/v1/upload-scanner-pdf", params=T, files={"file": ("../../evil.pdf", b"%PDF", "application/pdf")})
    check("upload filename sanitised", res.status_code == 200 and not (TMP / "evil.pdf").exists())

    print("\n5. Company deep-link compatibility")
    gp = client.get("/api/v1/gatepass/800001").json()
    legacy_keys = {"gate_pass_no", "container_no", "status", "folder_name", "folder_path", "error_message", "pdf_count", "metadata", "created_at"}
    check("deep-link payload keeps every v1.0 field", legacy_keys <= set(gp), set(gp) ^ legacy_keys)
    check("deep-link adds warehouse", gp.get("warehouse") == "Orugodawatta")
    check("deep-link viewer page still served", client.get("/gatepass-viewer.html?800001").status_code == 200)
    files = client.get("/api/v1/documents/800001/files", params=T).json()
    check("files endpoint unchanged shape", {"folder", "files", "metadata"} <= set(files))

    print("\n6. AI chat bot Gate Pass folder lookup")
    r = client.post("/api/v1/chat", params=T, json={"message": "find this gatepass id folder 800005"}).json()
    act = r.get("action") or {}
    check("chat finds folder + returns open action", act.get("type") == "open_folder" and act.get("main_pdf") == "01_GatePass.pdf"
          and act.get("warehouse") == "Ekala" and act.get("month") == "2026-10", r)
    r = client.post("/api/v1/chat", params=T, json={"message": "open GP-999999"}).json()
    check("chat reports unknown gate pass", (r.get("action") or {}).get("type") == "gatepass_not_found", r)
    from src.api.routes import _extract_gate_pass_request as ext
    check("chat ignores normal questions", ext("how many exceptions this month?") is None and ext("status of container MSKU9021841") is None)

    print("\n7. Migration on a v1.0 database")
    import sqlite3
    from sqlalchemy import create_engine
    from src.database.migrations import run_migrations
    old = TMP / "v10.db"
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE document_processes (id VARCHAR NOT NULL PRIMARY KEY, gate_pass_no VARCHAR, container_no VARCHAR, status VARCHAR, folder_path VARCHAR, error_message VARCHAR, extracted_data JSON, validation_status JSON, created_at DATETIME DEFAULT (CURRENT_TIMESTAMP), updated_at DATETIME)")
    con.execute("INSERT INTO document_processes (id, gate_pass_no, status) VALUES ('1', '1', 'VALID')")
    con.commit(); con.close()
    eng = create_engine(f"sqlite:///{old.as_posix()}")
    run_migrations(eng); run_migrations(eng)  # idempotent
    con = sqlite3.connect(old)
    check("legacy rows labelled General, no data lost", con.execute("SELECT id, warehouse FROM document_processes").fetchall() == [("1", "General")])
    con.close(); eng.dispose()

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
