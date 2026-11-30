"""
Layer 3 — OCR Extraction (runs for EVERY document)
===================================================

Finds the DELIVERY NOTE (outbound / GDN) or GOODS RECEIVED NOTE (inbound / GRN)
page inside the scanned package and reads the 5 key fields:

    doc_number   GDN0000012491 / GRN-34686
    gate_pass_no 721088
    doc_date     2026-08-14
    customer     INQUBE GLOBAL (PVT) LTD
    vehicle_no   PX-5307

plus doc_type (GDN / GRN) and doc_direction (OUT / IN).

OCR engine
----------
* Azure AI Document Intelligence ("prebuilt-read") when
  AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT + _KEY are set in .env.
  Only the GRN / Delivery Note page(s) are sent (max OCR_MAX_PAGES), never the
  whole bundle, so the cost stays around $0.0015-0.005 per gate pass.
* The text layer the Kodak scanner embeds in some PDFs (free, instant).
* Image-only scans (no text layer) without Azure: RapidOCR, a free OCR engine
  that runs on the server itself (vendor/ folder, no account needed).

Both sources are converted to the same list of words with positions, so the
label → value rules below work identically for either.

Real-world variations handled (from production samples):
* Title:      DELIVERY NOTE  /  GOODS RECEIVED NOTE
* Number:     GDN NUMBER  /  GRN NO  /  "CRN NO" (common OCR misread)
* Dates:      14-Aug-2026  /  8/15/2026 5:00:35 PM  /  14 Aug 2026
* Vehicles:   PX-5307 / LH-5703 / 47-2938 (and O↔0 misreads such as LH-57O3)
* Two-column layout (left box + right box on the same text line)
* The GRN / DN page repeated several times → majority vote per field
* Blank duplex back pages are skipped; the customer's own
  "GATE PASS FOR GENERAL ITEMS" page is never treated as a GRN / DN.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from datetime import datetime
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF

from src.config import settings
from src.agents.state import ProcessState

FIELDS = ("doc_number", "gate_pass_no", "doc_date", "customer", "vehicle_no")

# A word on a page: (text, x0, y0, x1, y1) with coordinates normalised to 0..1
Word = Tuple[str, float, float, float, float]


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------

def _norm_token(t: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (t or "").upper())


def _compact(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _fix_digits(s: str) -> str:
    """OCR letter→digit fixes for parts that must be numeric."""
    return (s.replace("O", "0").replace("o", "0").replace("D", "0")
             .replace("I", "1").replace("l", "1").replace("|", "1")
             .replace("S", "5").replace("B", "8"))


# ---------------------------------------------------------------------------
# Page classification
# ---------------------------------------------------------------------------

def _page_kind(text: str) -> Optional[str]:
    """Returns 'GDN', 'GRN' or None for a page's text."""
    c = _compact(text)
    if not c:
        return None
    if "GATEPASSFORGENERALITEMS" in c:          # customer's own gate pass
        return None
    if "DELIVERYNOTE" in c or re.search(r"GDN0*\d{5,}", c):
        return "GDN"
    if "GOODSRECEIVEDNOTE" in c or "GOODSRECEIVED" in c or re.search(r"[GC]RN\d{4,}", c):
        return "GRN"
    # Fuzzy title match (OCR damage such as "GOODS RECEIVEO NOTE")
    for title, kind in (("DELIVERYNOTE", "GDN"), ("GOODSRECEIVEDNOTE", "GRN")):
        n = len(title)
        for i in range(0, max(1, len(c) - n + 1), 2):
            if _similar(c[i:i + n], title) >= 0.85:
                return kind
    return None


def _looks_blank(page) -> bool:
    """Duplex back pages: almost no text and almost no ink."""
    try:
        if len(page.get_text("text").strip()) > 25:
            return False
        # Light printed forms are faint when shrunk, so sample at 40 DPI and count
        # anything darker than light-grey: blank backs < 0.5 %, real pages > 3 %.
        pix = page.get_pixmap(dpi=40, colorspace=fitz.csGRAY)
        data = pix.samples
        dark = sum(1 for b in data if b < 180)
        return dark / max(1, len(data)) < 0.005
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Word sources
# ---------------------------------------------------------------------------

def _words_from_text_layer(page) -> List[Word]:
    w, h = page.rect.width or 1, page.rect.height or 1
    out = []
    for x0, y0, x1, y1, text, *_ in page.get_text("words"):
        text = (text or "").strip()
        if text:
            out.append((text, x0 / w, y0 / h, x1 / w, y1 / h))
    return out


def _azure_configured() -> bool:
    return bool(settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and settings.AZURE_DOCUMENT_INTELLIGENCE_KEY)


_azure_client = None


def _get_azure_client():
    global _azure_client
    if _azure_client is None:
        from azure.ai.formrecognizer import DocumentAnalysisClient
        from azure.core.credentials import AzureKeyCredential
        _azure_client = DocumentAnalysisClient(
            endpoint=settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT,
            credential=AzureKeyCredential(settings.AZURE_DOCUMENT_INTELLIGENCE_KEY),
        )
    return _azure_client


def _words_from_azure(page) -> Optional[List[Word]]:
    """OCR one page with Azure Document Intelligence. None on failure."""
    try:
        pix = page.get_pixmap(dpi=200, colorspace=fitz.csGRAY)
        img = pix.tobytes("png")
        poller = _get_azure_client().begin_analyze_document(settings.AZURE_OCR_MODEL, document=io.BytesIO(img))
        result = poller.result()
        if not result.pages:
            return []
        p = result.pages[0]
        pw, ph = float(p.width or 1), float(p.height or 1)
        out = []
        for wd in p.words or []:
            poly = wd.polygon or []
            if not poly:
                continue
            xs = [pt.x for pt in poly]
            ys = [pt.y for pt in poly]
            out.append((wd.content, min(xs) / pw, min(ys) / ph, max(xs) / pw, max(ys) / ph))
        return out
    except Exception as e:
        print(f"[Layer 3] Azure OCR failed, falling back to scanner text layer: {e}")
        return None


# ---------------------------------------------------------------------------
# Free local OCR (RapidOCR) for image-only scans
# ---------------------------------------------------------------------------

_local_engine = None
_local_failed = False


def _get_local_engine():
    """RapidOCR engine, loaded once.  Looks in the project's vendor/ folder too
    (appended last, so the server's own numpy / opencv always win)."""
    global _local_engine, _local_failed
    if _local_engine is not None or _local_failed:
        return _local_engine
    try:
        import sys
        vendor = str(settings.BASE_DIR / "vendor")
        if vendor not in sys.path:
            sys.path.append(vendor)
        from rapidocr_onnxruntime import RapidOCR
        _local_engine = RapidOCR()
        print("[Layer 3] Local OCR engine (RapidOCR) loaded")
    except Exception as e:
        _local_failed = True
        print(f"[Layer 3] Local OCR (RapidOCR) not available: {e}")
    return _local_engine


def _words_from_local_ocr(page, top_fraction: float = 0.5) -> Optional[List[Word]]:
    """OCR the top part of a page (where the GRN / Delivery Note box is) at 300 DPI."""
    engine = _get_local_engine()
    if engine is None:
        return None
    try:
        import numpy as np
        import cv2
        rect = page.rect
        clip = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * top_fraction)
        dpi = 300
        pix = page.get_pixmap(dpi=dpi, clip=clip, colorspace=fitz.csGRAY)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        result, _ = engine(img)
        scale = 72.0 / dpi
        pw, ph = rect.width or 1, rect.height or 1
        out: List[Word] = []
        for item in result or []:
            box, text = item[0], str(item[1] or "").strip()
            if not text:
                continue
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            x0 = clip.x0 + min(xs) * scale
            x1 = clip.x0 + max(xs) * scale
            y0 = clip.y0 + min(ys) * scale
            y1 = clip.y0 + max(ys) * scale
            # A line box -> words, spread across the box by character count
            parts = text.split()
            total = max(1, len(text))
            pos = 0
            for part in parts:
                start = text.find(part, pos)
                end = start + len(part)
                pos = end
                wx0 = x0 + (x1 - x0) * start / total
                wx1 = x0 + (x1 - x0) * end / total
                out.append((part, wx0 / pw, y0 / ph, wx1 / pw, y1 / ph))
        return out
    except Exception as e:
        print(f"[Layer 3] Local OCR failed on a page: {e}")
        return None


# ---------------------------------------------------------------------------
# Rows + label → value extraction
# ---------------------------------------------------------------------------

def _rows(words: List[Word]) -> List[List[Word]]:
    """Group words into text rows by vertical centre."""
    if not words:
        return []
    heights = sorted(w[4] - w[2] for w in words)
    med_h = heights[len(heights) // 2] or 0.01
    tol = med_h * 0.6
    items = sorted(words, key=lambda w: ((w[2] + w[4]) / 2, w[1]))
    rows, cur, cur_y = [], [], None
    for w in items:
        cy = (w[2] + w[4]) / 2
        if cur and abs(cy - cur_y) > tol:
            rows.append(sorted(cur, key=lambda t: t[1]))
            cur = []
        if not cur:
            cur_y = cy
        cur.append(w)
        cur_y = (cur_y * (len(cur) - 1) + cy) / len(cur)
    if cur:
        rows.append(sorted(cur, key=lambda t: t[1]))
    return rows


# Label definitions: token sequences (fuzzy matched).  The first matching row
# (top → bottom) whose value passes the field's check wins.
LABELS: Dict[str, List[List[str]]] = {
    "doc_number":   [["GDN", "NUMBER"], ["GDN", "NO"], ["GRN", "NUMBER"], ["GRN", "NO"],
                     ["CRN", "NO"], ["GRM", "NO"], ["GON", "NUMBER"]],
    "gate_pass_no": [["GATE", "PASS", "NO"], ["GATE", "PASS", "NUMBER"], ["GATEPASS", "NO"]],
    "doc_date":     [["DATE"]],
    "customer":     [["CUSTOMER"]],
    "vehicle_no":   [["VEHICLE", "NO"], ["VEHICLE", "NUMBER"], ["VEHICLENO"]],
}

# Words that start another label — a value stops before them
STOP_TOKENS = {"CONTAINER", "VEHICLE", "DOCK", "START", "FINISHED", "SEAL", "DELIVERY",
               "ADDRESS", "RECEIVED", "SUPPLIER", "GATE", "DATE", "CUSTOMER", "GDN", "GRN", "CRN"}


def _token_match(tok: str, want: str) -> bool:
    if tok == want:
        return True
    if len(want) <= 3:
        return False if len(tok) != len(want) else _similar(tok, want) >= 0.66 and tok[-1] == want[-1]
    return _similar(tok, want) >= 0.8


def _find_label(row: List[Word], seq: List[str]) -> Optional[int]:
    """Index of the first word AFTER the label (and its colon) in the row."""
    toks = [_norm_token(w[0]) for w in row]
    n = len(seq)
    # OCR sometimes glues the label words together: "GRNNO:", "VEHICLENO", "GATEPASSNO"
    glued = "".join(seq)
    if len(glued) >= 5:
        for i in range(len(toks)):
            acc = ""
            for k in range(i, min(i + 4, len(toks))):
                acc += toks[k]
                if len(acc) > len(glued) + 1:
                    break
                if acc == glued or (abs(len(acc) - len(glued)) <= 1 and _similar(acc, glued) >= 0.88):
                    if seq == ["DATE"] or (seq[0] == "DATE" and i > 0 and toks[i - 1] in {"IN", "OUT", "EXP"}):
                        break
                    j = k + 1
                    while j < len(row) and _norm_token(row[j][0]) == "":
                        j += 1
                    return j
    for i in range(len(toks) - n + 1):
        if all(_token_match(toks[i + k], seq[k]) for k in range(n)):
            # "DATE" must be a label on its own (not VEHICLE IN DATE / EXP DATE)
            if seq == ["DATE"] and i > 0 and toks[i - 1] in {"IN", "OUT", "EXP", "VEHICLE", "OF"}:
                continue
            j = i + n
            # skip colon / dash tokens
            while j < len(row) and _norm_token(row[j][0]) == "":
                j += 1
            return j
    return None


def _value_after(row: List[Word], start: int, max_gap: float = 0.035) -> str:
    """Words after the label: the first word at any distance, then continue
    while the horizontal gap stays small and no new label starts."""
    vals, prev_x1 = [], None
    for w in row[start:]:
        tok = _norm_token(w[0])
        if prev_x1 is not None:
            if w[1] - prev_x1 > max_gap:
                break
            if tok in STOP_TOKENS:
                break
        txt = w[0].strip().lstrip(":").strip()
        if txt in ("", ":", "-"):
            prev_x1 = w[3]
            continue
        vals.append(txt)
        prev_x1 = w[3]
    return " ".join(vals).strip(" :-")


# ---------------------------------------------------------------------------
# Value normalisation / validation
# ---------------------------------------------------------------------------

def _norm_doc_number(raw: str, kind: Optional[str]) -> Optional[str]:
    c = _compact(raw)
    m = re.search(r"G[D0O]N([0-9OIl]{6,})", c)
    if m:
        return "GDN" + _fix_digits(m.group(1))
    m = re.search(r"[GC]R[NM]-?([0-9OIlS]{3,})", raw.upper().replace(" ", "")) or re.search(r"[GC]R[NM]([0-9OIlS]{3,})", c)
    if m:
        return "GRN-" + _fix_digits(m.group(1))
    if kind and re.fullmatch(r"[0-9OIl]{4,}", c or ""):
        return ("GDN" if kind == "GDN" else "GRN-") + _fix_digits(c)
    return None


def _norm_gate_pass(raw: str) -> Optional[str]:
    m = re.search(r"[0-9OIl]{5,8}", (raw or "").replace(" ", ""))
    if not m:
        return None
    v = _fix_digits(m.group(0))
    return v if v.isdigit() else None


_DATE_FORMATS = ("%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d")


def _norm_date(raw: str) -> Optional[str]:
    """Returns ISO yyyy-mm-dd or None."""
    s = (raw or "").strip()
    if not s:
        return None
    s = re.sub(r"\s+", " ", s)
    cand = [s, s.split(" ")[0], " ".join(s.split(" ")[:3])]
    for c in cand:
        c = c.strip(" ,.")
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(c, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    m = re.search(r"(\d{1,2})\s*[-/ ]?\s*([A-Za-z]{3})[A-Za-z]*\s*[-/ ]?\s*(\d{4})", s)
    if m:
        try:
            return datetime.strptime(f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "%d-%b-%Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(1)), int(m.group(2))).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def _norm_vehicle(raw: str) -> Optional[str]:
    s = (raw or "").upper().strip()
    s = re.sub(r"\s*-\s*", "-", s)
    s = s.split(" ")[0] if re.match(r"^[A-Z0-9]{1,3}-[A-Z0-9]{3,4}\b", s) else s
    m = re.search(r"([A-Z0-9]{1,3}(?: [A-Z]{2,3})?)-([0-9OILSB]{4})\b", s)
    if not m:
        return None
    head, tail = m.group(1), _fix_digits(m.group(2))
    if not tail.isdigit():
        return None
    return f"{head}-{tail}"


def _norm_customer(raw: str) -> Optional[str]:
    s = re.sub(r"\s+", " ", (raw or "")).strip(" :-|")
    # OCR may drop spaces: "LINEAAQUA(PVT)LTD" -> "LINEAAQUA (PVT) LTD"
    s = re.sub(r"\s*\(\s*(PVT|PRIVATE)\s*\)\s*", r" (\1) ", s, flags=re.I)
    s = re.sub(r"(?<=[A-Za-z)])(LTD|LIMITED|PLC)\b", r" \1", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) < 3 or not re.search(r"[A-Za-z]{2}", s):
        return None
    if _norm_token(s) in STOP_TOKENS:
        return None
    return s.upper()


def _parse_page(words: List[Word], kind: Optional[str]) -> Dict[str, Optional[str]]:
    rows = _rows(words)
    out: Dict[str, Optional[str]] = {f: None for f in FIELDS}
    normalisers = {
        "doc_number": lambda v: _norm_doc_number(v, kind),
        "gate_pass_no": _norm_gate_pass,
        "doc_date": _norm_date,
        "customer": _norm_customer,
        "vehicle_no": _norm_vehicle,
    }
    for field, seqs in LABELS.items():
        for row in rows:
            for seq in seqs:
                j = _find_label(row, seq)
                if j is None:
                    continue
                val = normalisers[field](_value_after(row, j))
                if val:
                    out[field] = val
                    break
            if out[field]:
                break

    # Regex fallbacks over the whole page (labels damaged / missing)
    full = " ".join(w[0] for w in sorted(words, key=lambda w: (round((w[2] + w[4]) / 2, 2), w[1])))
    if not out["doc_number"]:
        out["doc_number"] = _norm_doc_number(full, None)
    if not out["gate_pass_no"]:
        m = re.search(r"GATE\s*PASS\s*N[O0]\.?\s*[:\-]?\s*([0-9OIl]{5,8})", full, re.I)
        if m:
            out["gate_pass_no"] = _norm_gate_pass(m.group(1))
    return out


# ---------------------------------------------------------------------------
# Gate pass page fallback (packages WITHOUT a GRN / Delivery Note page,
# e.g. Batapotha / SPAR: gate pass + audit checklists + item list)
# ---------------------------------------------------------------------------

GATEPASS_LABELS: Dict[str, List[List[str]]] = {
    "doc_date":     [["VEHICLE", "IN", "DATE"], ["VEHICLEINDATE"]],
    "vehicle_no":   [["VEHICLE", "NUMBER"], ["VEHICLE", "NO"], ["VEHICLENUMBER"]],
    "gate_pass_no": [["GATE", "PASS"]],
    "appointment":  [["APPOINTMENT", "ID"], ["APPOINTMENTID"]],
    "client_code":  [["CLIENT", "CODE"], ["CLIENTCODE"]],
}
# Header names that are the warehouse operator, not the customer
OPERATOR_NAMES = ("LOGISTICSPARK", "EXPOLANKA", "EXPOFREIGHT", "EFLGLOBAL")


def _direction_from_text(text: str) -> Optional[str]:
    c = _compact(text)
    has_in = "INBOUND" in c or "UNLOADING" in c or "GOODSRECEIVED" in c
    has_out = "OUTBOUND" in c or "DELIVERYNOTE" in c or ("LOADING" in c.replace("UNLOADING", ""))
    if has_in and not has_out:
        return "IN"
    if has_out and not has_in:
        return "OUT"
    return None


def _parse_gate_pass(words: List[Word]) -> Dict[str, Optional[str]]:
    rows = _rows(words)
    out: Dict[str, Optional[str]] = {"doc_date": None, "vehicle_no": None, "gate_pass_no": None,
                                     "direction": None, "customer": None, "client_code": None}
    norm = {"doc_date": _norm_date, "vehicle_no": _norm_vehicle, "gate_pass_no": _norm_gate_pass,
            "appointment": lambda v: v.strip() or None, "client_code": lambda v: v.strip().upper() or None}
    for field, seqs in GATEPASS_LABELS.items():
        found = None
        for row in rows:
            for seq in seqs:
                j = _find_label(row, seq)
                if j is None:
                    continue
                found = norm[field](_value_after(row, j, max_gap=0.06))
                if found:
                    break
            if found:
                break
        if field == "appointment":
            if found:
                out["direction"] = "IN" if "INBOUND" in found.upper() else "OUT" if "OUTBOUND" in found.upper() else None
        else:
            out[field] = found
    # Customer = company name printed at the top of the gate pass (above DESTINATION LOCATION),
    # unless it is the warehouse operator's own name.
    for row in rows[:3]:
        line = " ".join(w[0] for w in row).strip()
        c = _compact(line)
        if not line or "DESTINATION" in c or "GATEPASS" in c:
            continue
        if any(op in c for op in OPERATOR_NAMES):
            break
        cust = _norm_customer(line)
        if cust and len(c) >= 4:
            out["customer"] = cust
            break
    if not out["direction"]:
        out["direction"] = _direction_from_text(" ".join(w[0] for w in words))
    return out


def _customer_from_text(text: str) -> Optional[str]:
    """'CUSTOMER / ACCOUNT: SPAR (PVT) LTD / EXPO LANKA ...' -> 'SPAR (PVT) LTD'."""
    m = re.search(r"CUSTOMER\s*(?:/\s*ACCOUNT)?\s*[:\-]\s*([^\n]+)", text or "", re.I)
    if not m:
        return None
    first = m.group(1).split("/")[0]
    return _norm_customer(first)


def _po_numbers_from_text(pages_text) -> List[str]:
    """PO numbers from item lists (a '..._PO_NUMBER' column: numbers repeated on
    many rows) or explicit 'PO : xxx' labels.  Phone numbers etc. are ignored."""
    if isinstance(pages_text, str):
        pages_text = [pages_text]
    pos: List[str] = []
    for t in pages_text:
        t = t or ""
        for m in re.finditer(r"\bP\.?O\.?\s*(?:NO|NUMBER)?\s*[:#]\s*([A-Z0-9][A-Z0-9\-/]{4,30})", t, re.I):
            pos.append(m.group(1).strip().upper())
        if re.search(r"PO[_\s]*NUMBER", t, re.I):
            counts = Counter(re.findall(r"\b(\d{10,14})\b", t))
            pos += [n for n, c in counts.most_common() if c >= 2]
    seen, out = set(), []
    for p in pos:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out[:20]


# ---------------------------------------------------------------------------
# Main step
# ---------------------------------------------------------------------------

def _collect_pages(pdf_files: List[str]):
    """Yields (doc, page_index, page) for every page of every sub-PDF."""
    for path in pdf_files:
        if not str(path).lower().endswith(".pdf"):
            continue
        try:
            doc = fitz.open(path)
        except Exception as e:
            print(f"[Layer 3] Could not open {path}: {e}")
            continue
        for i in range(len(doc)):
            yield doc, i, doc[i]


def extract_document_fields(pdf_files: List[str]) -> Dict:
    """Pure function (no state): returns the extraction result dict."""
    max_pages = max(1, int(settings.OCR_MAX_PAGES))
    use_azure = _azure_configured()

    candidates = []          # (kind, page) found via the text layer
    unknown_pages = []       # non-blank pages without a usable text layer
    opened = []
    first_page = None        # the gate pass (splitter always puts it first)
    all_text = []
    for doc, i, page in _collect_pages(pdf_files):
        if doc not in opened:
            opened.append(doc)
        if first_page is None:
            first_page = page
        text = page.get_text("text")
        all_text.append(text)
        kind = _page_kind(text)
        if kind:
            candidates.append((kind, page))
        elif len(text.strip()) < 25 and not _looks_blank(page):
            unknown_pages.append(page)

    result = {f: None for f in FIELDS}
    result.update({"doc_type": None, "doc_direction": None, "ocr_engine": None, "doc_source": None,
                   "po_numbers": [], "pages_read": 0, "copies_found": len(candidates), "votes": {}})

    try:
        parsed = []
        engine = "azure" if use_azure else "text-layer"

        # Image-only scans (no text layer): find the GRN / Delivery Note page by
        # OCR-ing the non-blank pages after the gate pass (Azure, else local RapidOCR).
        if not candidates and unknown_pages:
            if use_azure:
                ocr_fn, budget = _words_from_azure, max_pages + 1
            else:
                ocr_fn, budget = _words_from_local_ocr, max(1, int(settings.LOCAL_OCR_MAX_PAGES))
                engine = "local-ocr"
            pages = unknown_pages[1:] if len(unknown_pages) > 1 else unknown_pages
            for page in pages[:budget]:
                words = ocr_fn(page)
                result["pages_read"] += 1
                if words is None:            # engine unavailable / failed
                    if not use_azure:
                        engine = "none (image-only scan, no OCR engine)"
                        break
                    continue
                kind = _page_kind(" ".join(w[0] for w in words))
                if not kind:
                    continue
                fields = _parse_page(words, kind)
                parsed.append((kind, fields))
                result["copies_found"] += 1
                if all(fields.get(f) for f in FIELDS):
                    break                    # one complete copy is enough

        for kind, page in candidates[:max_pages]:
            words = None
            if use_azure:
                words = _words_from_azure(page)
                result["pages_read"] += 1
                if words is None:
                    engine = "text-layer (azure failed)"
            if not words:
                words = _words_from_text_layer(page)
            parsed.append((kind, _parse_page(words, kind)))

        # Copies beyond the OCR budget still vote using their (free) text layer
        for kind, page in candidates[max_pages:]:
            parsed.append((kind, _parse_page(_words_from_text_layer(page), kind)))

        if parsed:
            kinds = Counter(k for k, _ in parsed)
            doc_kind = kinds.most_common(1)[0][0]
            for field in FIELDS:
                values = [p[field] for _, p in parsed if p.get(field)]
                if values:
                    counts = Counter(values)
                    best = counts.most_common(1)[0][0]
                    # Prefer the first copy (OCR'd by Azure) on a tie
                    top = counts[best]
                    for v in values:
                        if counts[v] == top:
                            best = v
                            break
                    result[field] = best
                    result["votes"][field] = dict(counts)
            # Doc number decides the type when present
            if result["doc_number"]:
                doc_kind = "GDN" if result["doc_number"].startswith("GDN") else "GRN"
            result["doc_type"] = doc_kind
            result["doc_direction"] = "OUT" if doc_kind == "GDN" else "IN"
            result["doc_source"] = "grn-dn-page"

        # ---- Gate pass fallback: fill whatever the GRN / DN page did not give
        if first_page is not None and not all(result.get(f) for f in ("doc_direction", "doc_date", "customer", "vehicle_no")):
            gp_words = None
            if len(first_page.get_text("text").strip()) > 25:
                gp_words = _words_from_text_layer(first_page)
            elif use_azure:
                gp_words = _words_from_azure(first_page)
                result["pages_read"] += 1
            else:
                gp_words = _words_from_local_ocr(first_page, top_fraction=0.45)
                result["pages_read"] += 1
                if gp_words is not None and engine == "text-layer":
                    engine = "local-ocr"
            if gp_words:
                gpf = _parse_gate_pass(gp_words)
                result["gate_pass_page"] = gpf
                if not result["doc_direction"] and gpf.get("direction"):
                    result["doc_direction"] = gpf["direction"]
                for f in ("doc_date", "vehicle_no", "gate_pass_no"):
                    if not result.get(f) and gpf.get(f):
                        result[f] = gpf[f]
                if not result.get("customer"):
                    result["customer"] = gpf.get("customer") or _customer_from_text("\n".join(all_text))
                if not result["doc_source"] and any(gpf.get(k) for k in ("direction", "doc_date", "vehicle_no")):
                    result["doc_source"] = "gate-pass"

        # Direction from page titles (e.g. "...INBOUND AUDIT CHECKLIST") as a last resort
        if not result["doc_direction"]:
            result["doc_direction"] = _direction_from_text("\n".join(all_text[1:]))
        # No GRN / GDN page: the document type follows the direction, number stays empty
        if not result["doc_type"] and result["doc_direction"]:
            result["doc_type"] = "GRN" if result["doc_direction"] == "IN" else "GDN"

        result["po_numbers"] = _po_numbers_from_text(all_text)
        result["ocr_engine"] = engine
        return result
    finally:
        for d in opened:
            try:
                d.close()
            except Exception:
                pass


def layer3_ocr_extraction(state: ProcessState) -> ProcessState:
    """
    Layer 3: ALWAYS runs.  Reads GDN/GRN No, Gate Pass No, Date, Customer and
    Vehicle No from the Delivery Note / Goods Received Note page.
    """
    pdf_files = state.get("pdf_files", []) or []
    try:
        fields = extract_document_fields(pdf_files)
    except Exception as e:
        print(f"[Layer 3] OCR extraction crashed: {e}")
        fields = {f: None for f in FIELDS}
        fields.update({"doc_type": None, "doc_direction": None, "ocr_engine": "error", "error": str(e)})

    found = any(fields.get(f) for f in FIELDS)
    print(f"[Layer 3] OCR ({fields.get('ocr_engine')}): type={fields.get('doc_type')} "
          f"no={fields.get('doc_number')} gp={fields.get('gate_pass_no')} date={fields.get('doc_date')} "
          f"customer={fields.get('customer')} vehicle={fields.get('vehicle_no')}")

    new_state = {**state, "ocr_payload": fields, "layer3_success": found}

    # If the Gate Pass ID only came from the file name (no barcode), the number
    # printed on the GRN / Delivery Note is more trustworthy.
    ocr_gp = fields.get("gate_pass_no")
    if ocr_gp and (not state.get("gate_pass_no") or state.get("gate_pass_source") in (None, "filename")):
        new_state["gate_pass_no"] = ocr_gp
        new_state["gate_pass_source"] = "ocr"
        new_state["layer1_success"] = True
    return new_state
