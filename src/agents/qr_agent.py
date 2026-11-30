import re
import os
import fitz  # PyMuPDF
import numpy as np
import cv2
from pyzbar.pyzbar import decode, ZBarSymbol
import json
from pydantic import BaseModel
from src.agents.state import ProcessState


class GatePassQRPayload(BaseModel):
    gate_pass_no: str
    container_no: str


# Positional layout of the gate pass QR code (no labels inside the QR):
#   721631;2026/08/17 15:14:16;INBOUND;SUNSMD;LPPL;47-2938;MR PUSHPAKUMARA;;
QR_POSITIONS = ["gate_pass_no", "date_time", "direction", "client_code", "site", "vehicle_no", "driver"]


def get_images_from_pdfs(pdf_files, dpi_matrix: float = 2.0):
    """First page of every sub-PDF as an OpenCV BGR image (gate pass is page 1)."""
    images = []
    for file_path in pdf_files:
        if file_path.lower().endswith('.pdf'):
            try:
                doc = fitz.open(file_path)
                page = doc[0]
                pix = page.get_pixmap(matrix=fitz.Matrix(dpi_matrix, dpi_matrix))
                img_data = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                if pix.n == 4:
                    image = cv2.cvtColor(img_data, cv2.COLOR_BGRA2BGR)
                else:
                    image = cv2.cvtColor(img_data, cv2.COLOR_RGB2BGR)
                doc.close()
                images.append(image)
            except Exception as e:
                print(f"Error loading {file_path}: {e}")
        else:
            image = cv2.imread(file_path)
            if image is not None:
                images.append(image)
    return images


def layer1_qr_id(state: ProcessState) -> ProcessState:
    """
    Layer 1: read the Gate Pass ID from the barcode at the top of the gate pass.

    The gate pass carries a SECOND barcode at the bottom with the client code
    (IGPL / LA / SUNSMD ...).  That one is ignored — only a numeric barcode is
    accepted as the Gate Pass ID.  If no barcode can be read, the ID is taken
    from the scanner file name as a last resort (Layer 3 OCR may override it).
    """
    pdf_files = state.get("pdf_files", [])
    images = get_images_from_pdfs(pdf_files)

    gate_pass_no = None
    source = None

    for image in images:
        for obj in decode(image):
            data_str = obj.data.decode('utf-8', errors='ignore').strip().strip('*').strip()
            if re.fullmatch(r'\d{5,10}', data_str):
                gate_pass_no, source = data_str, "barcode"
                break
            # Legacy JSON QR with an ID field
            try:
                parsed = json.loads(data_str)
                if isinstance(parsed, dict):
                    lower_json = {k.lower().replace(" ", "_"): v for k, v in parsed.items()}
                    val = (lower_json.get('id') or lower_json.get('id_no') or
                           lower_json.get('gate_pass_id') or lower_json.get('gate_pass_no'))
                    if val and re.fullmatch(r'\d{5,10}', str(val).strip()):
                        gate_pass_no, source = str(val).strip(), "barcode"
                        break
            except Exception:
                pass
            # Positional QR (first field = gate pass)
            first = data_str.split(';')[0].strip()
            if ';' in data_str and re.fullmatch(r'\d{5,10}', first):
                gate_pass_no, source = first, "qr"
                break
        if gate_pass_no:
            break

    if not gate_pass_no:
        source_pdf = state.get("source_pdf")
        files_to_check = [source_pdf] if source_pdf else pdf_files
        for fp in files_to_check:
            if not fp:
                continue
            stem = os.path.splitext(os.path.basename(fp))[0]
            stem = re.sub(r"(?i)^(unsplit_|batch_split_\d+_)", "", stem)
            cleaned = re.sub(r"(?i)(gatepass|gate_pass|gate pass|gp[-_]?)", "", stem).strip("_- ")
            m = re.search(r"\d{5,10}", cleaned)
            if m:
                gate_pass_no, source = m.group(0), "filename"
                break

    if gate_pass_no:
        gate_pass_no = re.sub(r"[^\x20-\x7E]", "", gate_pass_no).strip()
        print(f"[Layer 1] Extracted Gate Pass ID: {gate_pass_no} (source: {source})")
        return {**state, "gate_pass_no": str(gate_pass_no), "gate_pass_source": source, "layer1_success": True}

    print("[Layer 1] No Gate Pass barcode found — Layer 3 OCR will try the GRN / Delivery Note")
    return {**state, "gate_pass_no": None, "gate_pass_source": None, "layer1_success": False}


def _decode_qr_strings(images) -> list:
    """All QR payloads on the gate pass page (plain + thresholded retry)."""
    found = []
    for image in images:
        try:
            objs = decode(image, symbols=[ZBarSymbol.QRCODE])
            if not objs:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                objs = decode(th, symbols=[ZBarSymbol.QRCODE])
            for o in objs:
                s = o.data.decode('utf-8', errors='ignore').strip().strip('*')
                if s:
                    found.append(s)
            if not objs:
                txt, _, _ = cv2.QRCodeDetector().detectAndDecode(image)
                if txt:
                    found.append(txt.strip())
        except Exception as e:
            print(f"[Layer 2] QR decode error: {e}")
        if found:
            break
    return found


def _parse_qr(data_str: str):
    """JSON QR, positional ';' QR, or legacy 'key: value;' QR."""
    try:
        parsed = json.loads(data_str)
        if isinstance(parsed, dict):
            return {k.lower().replace(" ", "_"): v for k, v in parsed.items()}
    except Exception:
        pass

    parts = [p.strip() for p in data_str.replace('\n', ';').split(';')]
    if len(parts) >= 3 and re.fullmatch(r'\d{5,10}', parts[0] or ''):
        payload = {}
        for i, key in enumerate(QR_POSITIONS):
            if i < len(parts) and parts[i]:
                payload[key] = parts[i]
        if payload.get("direction"):
            payload["direction"] = payload["direction"].upper()
        return payload

    kv = {}
    for item in parts:
        m = re.match(r'^\s*([A-Za-z][A-Za-z _/]{1,40})\s*:\s*(.+)$', item)
        if m:
            kv[m.group(1).strip().lower().replace(" ", "_")] = m.group(2).strip()
    return kv or None


def layer2_qr_details(state: ProcessState) -> ProcessState:
    """
    Layer 2: read the QR code if it is readable.  If it is not readable the
    document simply moves on to Layer 3 OCR — no error and no guessing
    (the client-code barcode is never used as a container number).
    """
    images = get_images_from_pdfs(state.get("pdf_files", []))
    qr_payload = None
    for data_str in _decode_qr_strings(images):
        qr_payload = _parse_qr(data_str)
        if qr_payload:
            break

    if qr_payload:
        if not qr_payload.get("gate_pass_no") and state.get("gate_pass_no"):
            qr_payload["gate_pass_no"] = state.get("gate_pass_no")
        print(f"[Layer 2] QR read: {list(qr_payload.keys())}")
        return {**state, "qr_payload": qr_payload, "qr_status": "read", "layer2_success": True}

    print("[Layer 2] QR not readable — skipped (Layer 3 OCR provides the details)")
    return {**state, "qr_payload": None, "qr_status": "not readable", "layer2_success": False}
