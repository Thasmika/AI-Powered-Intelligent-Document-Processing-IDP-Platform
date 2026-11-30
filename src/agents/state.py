from typing import TypedDict, List, Dict, Any, Optional

class ProcessState(TypedDict, total=False):
    """
    Represents the state of a document processing workflow in LangGraph.
    """
    # The temp directory where the big PDF was split into sub-PDFs
    folder_path: str
    pdf_files: List[str]

    # The original big PDF dropped by the scanner
    source_pdf: Optional[str]
    # Origin warehouse of the scan (set by the background job)
    warehouse: Optional[str]

    # Temp split directory — cleaned up after Folder Engine copies files out
    split_docs_dir: Optional[str]

    # Document Type Router (splitting stage): "GATEPASS" (normal set) | "POD" (delivery notes only)
    doc_category: Optional[str]
    # POD flow: the 4 delivery-note header fields + where the POD was saved
    pod_payload: Optional[Dict[str, Any]]
    pod_record: Optional[Dict[str, Any]]

    # Layer 1: Gate Pass ID from the barcode ("barcode" | "qr" | "filename" | "ocr")
    gate_pass_no: Optional[str]
    gate_pass_source: Optional[str]
    layer1_success: bool

    # Layer 2: QR code details (when readable)
    qr_payload: Optional[Dict[str, Any]]
    qr_status: Optional[str]          # "read" | "not readable"
    layer2_success: bool

    # Layer 3: OCR extraction (always runs) — GRN / Delivery Note fields
    ocr_payload: Optional[Dict[str, Any]]
    layer3_success: bool

    # Validation & Classification
    validation_status: str  # "PENDING", "VALID", "WARNING", "ERROR"
    validation_notes: List[str]
    warning_message: Optional[str]
    classified_documents: List[Dict[str, str]]

    # Storage
    final_folder_path: Optional[str]
    replaced: bool
    history: List[Dict[str, Any]]
    error_message: Optional[str]
