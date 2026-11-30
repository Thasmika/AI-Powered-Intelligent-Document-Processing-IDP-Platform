import os
import shutil
import re
import json
import numpy as np
import cv2
import fitz  # PyMuPDF
from typing import List, Optional
from pyzbar.pyzbar import decode
from src.agents.state import ProcessState


# ---------------------------------------------------------------------------
# Page-level boundary detection (Text + Barcode/QR for image-based scans)
# ---------------------------------------------------------------------------

def detect_gate_pass_boundary(page, zoom: float = 1.5) -> bool:
    """
    Returns True if this PDF page is a Gate Pass document.
    Works for BOTH text-based PDFs (digital) AND image-based PDFs (scanners).

    Checks:
    1. Text content: 'GATE PASS:' AND 'IN GATE SECURITY', or 'GATE PASS'
    2. Barcode / QR detection: Numeric Gate Pass ID (5-10 digits), 'GATE', 'GP',
       or structured EFL metadata with 'INBOUND' / 'OUTBOUND' / 'LPPL'.
    """
    # 1. Text-based detection (fastest).
    # A Delivery Note prints "GATE PASS NO :" as a field — never treat that page as a gate pass.
    try:
        text = page.get_text("text").upper()
        compact = re.sub(r"[^A-Z0-9]", "", text)
        is_delivery_note = "DELIVERYNOTE" in compact or re.search(r"GDN0*\d{5,}", compact) is not None
        if "IN GATE SECURITY" in text and "GATE PASS" in text:
            return True
        if "GATE PASS:" in text and not is_delivery_note:
            return True
    except Exception:
        pass

    # 2. Visual / Barcode / QR detection (for pure image scans without text layer)
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        img_data = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        if pix.n == 4:
            img = cv2.cvtColor(img_data, cv2.COLOR_BGRA2BGR)
        else:
            img = cv2.cvtColor(img_data, cv2.COLOR_RGB2BGR)

        decoded = decode(img)
        for obj in decoded:
            val = obj.data.decode('utf-8', errors='ignore').strip().strip('*')
            # Numeric Gate Pass ID barcode (e.g. 730136, 730062)
            if re.match(r'^\d{5,10}$', val):
                return True
            if "GATE" in val.upper() or "GP" in val.upper():
                return True
            # Semicolon-separated EFL Gate Pass string
            if ";" in val and any(k in val.upper() for k in ["OUTBOUND", "INBOUND", "LPPL", "EFL", "SECURITY"]):
                return True
            # JSON format
            try:
                pj = json.loads(val)
                if isinstance(pj, dict) and any(k in str(pj).lower() for k in ["gate_pass", "gatepass", "id_no", "gate_pass_no"]):
                    return True
            except Exception:
                pass
    except Exception as e:
        print(f"[Splitter] Warning: visual gate pass check failed on page: {e}")

    return False


# ---------------------------------------------------------------------------
# Core splitter: big PDF → individual sub-PDFs with Gate Pass strictly at TOP
# ---------------------------------------------------------------------------

def find_gate_pass_pages(doc, zoom: float = 1.5) -> List[int]:
    return [i for i in range(len(doc)) if detect_gate_pass_boundary(doc[i], zoom=zoom)]


def split_pdf_batch(batch_pdf_path: str, output_dir: str, gp_indices: Optional[List[int]] = None) -> List[str]:
    """
    Reads a scanner PDF batch and produces sub-document packages.

    CRITICAL RULES:
    1. NEVER drop any pages! All supporting documents (invoices, packing lists,
       customs documents, delivery notes) must be preserved.
    2. The Gate Pass document MUST ALWAYS stay at the TOP (page 1) of the PDF!
       If scanned out-of-order (e.g. Gate Pass is page 3), it is automatically
       reordered to page 1, followed by all supporting pages in sequence.
    3. If multiple Gate Passes are present in one big stack, split each into its
       own container package with its respective Gate Pass on top.
    """
    os.makedirs(output_dir, exist_ok=True)

    doc = fitz.open(batch_pdf_path)
    total_pages = len(doc)
    if total_pages == 0:
        doc.close()
        return []

    split_paths: List[str] = []

    # Identify which pages are Gate Passes (the router may already have done it)
    if gp_indices is None:
        gp_indices = find_gate_pass_pages(doc)

    print(f"[Splitter] Total pages: {total_pages}. Gate Pass detected at page index(es): {gp_indices}")

    # --- CASE A: Single Container Batch (Standard Warehouse Scan) ---
    # Either 1 Gate Pass detected, or 0 detected (fallback to treating whole file as one container)
    if len(gp_indices) <= 1:
        gp_page = gp_indices[0] if gp_indices else 0

        # Build page sequence: Gate Pass page FIRST, then all other pages
        ordered_pages = [gp_page] + [p for p in range(total_pages) if p != gp_page]

        writer = fitz.open()
        for p in ordered_pages:
            writer.insert_pdf(doc, from_page=p, to_page=p)

        out_path = os.path.join(output_dir, "batch_split_0.pdf")
        writer.save(out_path)
        writer.close()
        split_paths.append(out_path)
        print(f"[Splitter] Created unified container document with Gate Pass at top: {out_path} ({total_pages} pages)")

    # --- CASE B: Multi-Container Batch (Multiple Gate Passes in one scan stack) ---
    else:
        for i, gp_idx in enumerate(gp_indices):
            # All pages from this Gate Pass until the next Gate Pass
            next_gp_idx = gp_indices[i + 1] if i + 1 < len(gp_indices) else total_pages
            group_pages = list(range(gp_idx, next_gp_idx))

            # If there were leading pages before the first Gate Pass, attach them to the first group
            if i == 0 and gp_idx > 0:
                group_pages = [gp_idx] + list(range(0, gp_idx)) + list(range(gp_idx + 1, next_gp_idx))

            writer = fitz.open()
            for p in group_pages:
                writer.insert_pdf(doc, from_page=p, to_page=p)

            out_path = os.path.join(output_dir, f"batch_split_{i}.pdf")
            writer.save(out_path)
            writer.close()
            split_paths.append(out_path)
            print(f"[Splitter] Created multi-batch container document #{i+1} with Gate Pass at top: {out_path} ({len(group_pages)} pages)")

    doc.close()
    return split_paths


# ---------------------------------------------------------------------------
# LangGraph node: wraps split_pdf_batch and updates workflow state
# ---------------------------------------------------------------------------

def split_scanner_pdf(state: ProcessState) -> ProcessState:
    """
    Stage 1b: Splitter Agent (LangGraph node)

    Reads the original big scanner PDF stored in state['source_pdf'],
    splits/reorders it into sub-PDFs with Gate Pass at the top inside a temp directory,
    and updates state so downstream agents receive valid document paths.
    """
    if state.get("error_message"):
        return state

    source_pdf = state.get("source_pdf")
    if not source_pdf or not os.path.exists(source_pdf):
        return {**state, "error_message": "Source PDF missing or not found for splitting."}

    # ------------------------------------------------------------------
    # Document Type Router
    #   gate pass page found            -> GATEPASS (normal flow, unchanged)
    #   no gate pass page, first page
    #   is a Delivery Note              -> POD (proof of delivery flow)
    #   anything else                   -> GATEPASS flow as before (validation decides / DLQ)
    # ------------------------------------------------------------------
    gp_indices = None
    try:
        doc = fitz.open(source_pdf)
        try:
            gp_indices = find_gate_pass_pages(doc)
            if not gp_indices:
                # Second, sharper barcode look before deciding there is no gate pass
                gp_indices = find_gate_pass_pages(doc, zoom=3.0)
            if not gp_indices:
                from src.agents.pod_agent import read_delivery_note
                dn = read_delivery_note(doc)
                if dn.get("is_delivery_note"):
                    print(f"[Router] No gate pass page; delivery notes only -> POD "
                          f"(GDN={dn.get('gdn_number')}, GP={dn.get('gate_pass_no')})")
                    return {**state, "doc_category": "POD", "pod_payload": dn, "pdf_files": [source_pdf]}
                print(f"[Router] No gate pass page and not a POD ({dn.get('reason')}) -> normal flow")
        finally:
            doc.close()
    except Exception as e:
        print(f"[Router] Warning: document type check failed ({e}) -> normal flow")

    from src.config import settings
    pdf_stem = os.path.splitext(os.path.basename(source_pdf))[0]
    safe_stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in pdf_stem).strip()
    split_dir = str(settings.SCANNER_INPUT_DIR / "split_docs" / safe_stem)

    print(f"[Splitter] Processing '{os.path.basename(source_pdf)}' -> {split_dir}")

    try:
        split_paths = split_pdf_batch(source_pdf, split_dir, gp_indices)
    except Exception as e:
        return {**state, "error_message": f"PDF splitting failed: {e}"}

    if not split_paths:
        return {**state, "error_message": "No sub-PDFs produced from scanner PDF."}

    print(f"[Splitter] Produced {len(split_paths)} sub-document(s):")
    for p in split_paths:
        print(f"  - {os.path.basename(p)}")

    return {
        **state,
        "doc_category": "GATEPASS",
        "pdf_files": split_paths,
        "folder_path": split_dir,
        "split_docs_dir": split_dir,
    }
