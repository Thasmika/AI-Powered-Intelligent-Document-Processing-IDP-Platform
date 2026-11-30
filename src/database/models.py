from sqlalchemy import Column, Integer, String, JSON, DateTime
from sqlalchemy.sql import func
from src.database.session import Base

class DocumentProcess(Base):
    __tablename__ = "document_processes"

    id = Column(String, primary_key=True, index=True)
    gate_pass_no = Column(String, index=True)
    container_no = Column(String, index=True)
    status = Column(String, default="PENDING")

    # v1.1.0 — Multi-Warehouse: origin warehouse of the scan (e.g. "Orugodawatta").
    # Legacy / untagged records are labelled "General" (see src/database/migrations.py).
    warehouse = Column(String, index=True, default="General", nullable=True)

    folder_path = Column(String, nullable=True)
    error_message = Column(String, nullable=True)

    # v1.3.0 — fields read by Layer 3 OCR from the GRN / Delivery Note page
    doc_direction = Column(String(10), nullable=True)            # OUT / IN
    doc_type = Column(String(10), nullable=True)                 # GDN / GRN
    doc_number = Column(String(50), index=True, nullable=True)   # GDN0000012491 / GRN-34686
    doc_date = Column(String(20), nullable=True)                 # yyyy-mm-dd
    customer = Column(String(200), index=True, nullable=True)
    vehicle_no = Column(String(30), index=True, nullable=True)

    # Store all the extracted metadata and fallback info
    extracted_data = Column(JSON, nullable=True)

    # Store validation paths/warnings
    validation_status = Column(JSON, nullable=True)

    # Indexed for month-by-month categorization
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    full_name = Column(String, nullable=False, default="EFL User")
    role = Column(String, default="admin", nullable=False)  # "admin", "operator", "viewer"
    warehouse = Column(String, default="ALL", nullable=False)  # Warehouse assignment or "ALL"
    is_active = Column(Integer, default=1, nullable=False)  # 1=active, 0=inactive
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_login = Column(DateTime(timezone=True), nullable=True)


class ApiKey(Base):
    """
    API keys for external partner systems (read-only Gate Pass lookup).
    Only a SHA-256 hash of the key is stored — the plain key is shown ONCE at creation.
    """
    __tablename__ = "api_keys"

    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False)                         # e.g. "Head Office ERP"
    key_prefix = Column(String(16), nullable=False)               # first chars, to identify a key in lists
    key_hash = Column(String(64), unique=True, index=True, nullable=False)
    warehouse = Column(String, default="ALL", nullable=False)     # restrict lookups to one warehouse, or "ALL"
    is_active = Column(Integer, default=1, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_used_at = Column(DateTime(timezone=True), nullable=True)


class PodDocument(Base):
    """
    POD (Proof of Delivery): a scan that contains ONLY signed delivery notes
    (no gate pass page).  Saved under pod_documents/YYYY/MM/DD/POD_{gate_pass}/
    and, when that gate pass folder exists, copied into it as POD_{gate_pass}.pdf.
    The gate pass number may not exist in the system — the POD is saved anyway.
    """
    __tablename__ = "pod_documents"

    id = Column(String, primary_key=True, index=True)
    # The 4 delivery-note header fields
    gdn_number = Column(String(50), index=True, nullable=True)
    gate_pass_no = Column(String(30), index=True, nullable=True)
    pod_date = Column(String(20), index=True, nullable=True)       # yyyy-mm-dd
    customer = Column(String(200), index=True, nullable=True)

    warehouse = Column(String, index=True, default="General", nullable=True)
    folder_path = Column(String, nullable=True)        # relative to POD_DOCUMENTS_DIR, e.g. 2026/11/26/POD_743750
    file_name = Column(String, nullable=True)          # e.g. 01_POD.pdf
    gatepass_copy = Column(String, nullable=True)      # relative to EFL_DOCUMENTS_DIR, e.g. 2026/11/26/743750/POD_743750.pdf
    source_file = Column(String, nullable=True)        # original scanner PDF name
    ocr_engine = Column(String(60), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


class DriverPodSubmission(Base):
    """
    POD photos / documents sent by a container driver through the mobile
    driver link.  Waits for an admin: APPROVED -> saved as a normal POD
    (PodDocument, pod_id); DECLINED -> kept only in the Declined section,
    never linked to the main POD folder.
    """
    __tablename__ = "driver_pod_submissions"

    id = Column(String, primary_key=True, index=True)
    reference_no = Column(String(40), unique=True, index=True, nullable=False)   # DRV-20261128-0042
    status = Column(String(12), index=True, default="PENDING", nullable=False)   # PENDING / APPROVED / DECLINED

    # Driver details: not asked on the driver page any more (kept for old rows / future use)
    driver_name = Column(String(120), nullable=True)
    driver_phone = Column(String(30), index=True, nullable=True)
    vehicle_no = Column(String(40), index=True, nullable=True)
    gate_pass_no = Column(String(30), index=True, nullable=True)

    # The 4 POD fields: pre-filled by OCR, corrected by the admin on approval
    gdn_number = Column(String(50), nullable=True)
    pod_gate_pass_no = Column(String(30), index=True, nullable=True)
    pod_date = Column(String(20), nullable=True)
    customer = Column(String(200), nullable=True)
    ocr_status = Column(String(12), default="PENDING", nullable=True)             # PENDING / DONE / FAILED

    warehouse = Column(String, nullable=True)
    folder_path = Column(String, nullable=True)      # relative to DRIVER_POD_DIR, e.g. Pending/2026/11/28/DRV-20261128-0042
    page_count = Column(Integer, default=0)
    file_count = Column(Integer, default=0)
    files = Column(JSON, nullable=True)              # original file names
    client_ip = Column(String(64), nullable=True)

    reviewed_by = Column(String, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    decline_reason = Column(String(500), nullable=True)
    pod_id = Column(String, nullable=True)           # PodDocument.id once approved

    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
