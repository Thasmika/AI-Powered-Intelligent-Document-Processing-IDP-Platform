import re
from src.agents.state import ProcessState

_BAD = (None, "", "UNKNOWN", "UNKNOWN-GP", "Unknown")


def _vehicle_key(v):
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper()).replace("O", "0")


def _qr_date(qr: dict):
    m = re.match(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", str(qr.get("date_time") or ""))
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def validate_gate_pass(state: ProcessState) -> ProcessState:
    """
    Validation: cross-checks the three sources.

        Gate Pass ID   barcode (Layer 1)  vs  GRN / Delivery Note (Layer 3)  [vs QR]
        Vehicle No     OCR  vs  QR (when the QR was readable)
        Date           OCR  vs  QR date
        Type           OCR (GDN / GRN)  vs  QR INBOUND / OUTBOUND

    VALID   → everything found and consistent
    WARNING → something missing or different (listed in the Exceptions page)
    ERROR   → no Gate Pass ID from any source (Dead-Letter Queue)
    """
    if state.get("error_message") or state.get("validation_status") == "ERROR":
        return state

    gp = (state.get("gate_pass_no") or "").strip()
    qr = state.get("qr_payload") or {}
    ocr = state.get("ocr_payload") or {}
    notes = []

    if gp in _BAD:
        return {**state, "validation_status": "ERROR", "validation_notes": ["Gate Pass number not found (barcode, QR and OCR)"],
                "warning_message": "Gate Pass number not found (barcode, QR and OCR)"}

    if state.get("gate_pass_source") == "filename":
        notes.append("Gate Pass number taken from the file name (barcode unreadable)")

    if not any(ocr.get(k) for k in ("doc_number", "gate_pass_no", "customer", "vehicle_no", "doc_date")):
        notes.append("GRN / Delivery Note page not found or unreadable")
    elif ocr.get("doc_source") == "gate-pass":
        # Package without a GRN / Delivery Note page (e.g. Batapotha / SPAR):
        # details come from the gate pass — no GRN / GDN number is expected.
        if not ocr.get("doc_direction"):
            notes.append("IN / OUT not found on the gate pass")
        if not ocr.get("doc_date"):
            notes.append("Date not found")
        if not ocr.get("vehicle_no"):
            notes.append("Vehicle number not found")
    else:
        if not ocr.get("doc_number"):
            notes.append("GDN / GRN number not found")
        elif not re.fullmatch(r"GDN\d{6,}|GRN-\d{3,}", ocr["doc_number"]):
            notes.append(f"Unexpected GDN / GRN number format: {ocr['doc_number']}")
        if not ocr.get("doc_date"):
            notes.append("Date not found")
        if not ocr.get("customer"):
            notes.append("Customer not found")
        if not ocr.get("vehicle_no"):
            notes.append("Vehicle number not found")
        if ocr.get("gate_pass_no") and ocr["gate_pass_no"] != gp:
            notes.append(f"Gate Pass mismatch: barcode {gp} vs GRN/Delivery Note {ocr['gate_pass_no']}")

    # QR cross-checks (only when the QR was readable)
    if qr:
        qgp = str(qr.get("gate_pass_no") or "").strip()
        if qgp and qgp != gp:
            notes.append(f"Gate Pass mismatch: barcode {gp} vs QR {qgp}")
        if qr.get("vehicle_no") and ocr.get("vehicle_no") and _vehicle_key(qr["vehicle_no"]) != _vehicle_key(ocr["vehicle_no"]):
            notes.append(f"Vehicle mismatch: QR {qr['vehicle_no']} vs OCR {ocr['vehicle_no']}")
        qd = _qr_date(qr)
        if qd and ocr.get("doc_date") and qd != ocr["doc_date"]:
            notes.append(f"Date differs: QR {qd} vs OCR {ocr['doc_date']}")
        direction = str(qr.get("direction") or "").upper()
        if direction in ("INBOUND", "OUTBOUND") and ocr.get("doc_direction"):
            expected = "IN" if direction == "INBOUND" else "OUT"
            if expected != ocr["doc_direction"]:
                notes.append(f"Type mismatch: QR {direction} vs document {ocr.get('doc_type')}")

    if notes:
        return {**state, "validation_status": "WARNING", "validation_notes": notes, "warning_message": "; ".join(notes)}
    return {**state, "validation_status": "VALID", "validation_notes": [], "warning_message": None}
