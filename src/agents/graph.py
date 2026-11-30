from langgraph.graph import StateGraph, END
from src.agents.state import ProcessState
from src.agents.splitter_agent import split_scanner_pdf
from src.agents.qr_agent import layer1_qr_id, layer2_qr_details
from src.agents.ocr_agent import layer3_ocr_extraction
from src.agents.validation_agent import validate_gate_pass
from src.agents.classification_agent import classify_document
from src.agents.folder_engine import folder_management
from src.agents.pod_agent import pod_storage
from src.telemetry import track_performance

@track_performance("dlq_routing")
def dlq_routing(state: ProcessState) -> ProcessState:
    # Dead-Letter Queue processing
    print(f"[DLQ] Document routed to DLQ: {state.get('source_pdf') or state.get('folder_path')}. "
          f"Reason: {state.get('error_message')}")
    return state

def route_after_validation(state: ProcessState) -> str:
    status = state.get("validation_status")
    gate_pass_no = state.get("gate_pass_no")
    
    # If the document is VALID, or it has a WARNING but we still managed to extract a Gate Pass ID, 
    # we can proceed to folder creation.
    if status == "VALID" or (status == "WARNING" and gate_pass_no and gate_pass_no != "UNKNOWN"):
        return "classification"
    else:
        return "dlq"

def route_after_split(state: ProcessState) -> str:
    """Document Type Router: delivery-notes-only scans (no gate pass page) are PODs."""
    return "pod" if state.get("doc_category") == "POD" and not state.get("error_message") else "gatepass"

# ---------------------------------------------------------------------------
# Build the LangGraph workflow
# ---------------------------------------------------------------------------
workflow = StateGraph(ProcessState)

workflow.add_node("splitting", track_performance("splitter_agent")(split_scanner_pdf))
workflow.add_node("layer1_qr_id", track_performance("layer1_qr_id")(layer1_qr_id))
workflow.add_node("layer2_qr_details", track_performance("layer2_qr_details")(layer2_qr_details))
workflow.add_node("layer3_ocr", track_performance("layer3_ocr")(layer3_ocr_extraction))
workflow.add_node("validation", track_performance("validation_agent")(validate_gate_pass))
workflow.add_node("classification", track_performance("classification_agent")(classify_document))
workflow.add_node("storage", track_performance("folder_engine")(folder_management))
workflow.add_node("dlq", dlq_routing)
workflow.add_node("pod_storage", track_performance("pod_storage")(pod_storage))

# Edges & Routing
workflow.set_entry_point("splitting")

# v1.3.0 flow — every layer runs in order:
#   Layer 1 barcode (Gate Pass ID) -> Layer 2 QR (if readable) -> Layer 3 OCR (always)
#   POD (delivery notes only, no gate pass page): splitting -> pod_storage -> END
workflow.add_conditional_edges("splitting", route_after_split, {
    "gatepass": "layer1_qr_id",
    "pod": "pod_storage",
})
workflow.add_edge("pod_storage", END)
workflow.add_edge("layer1_qr_id", "layer2_qr_details")
workflow.add_edge("layer2_qr_details", "layer3_ocr")
workflow.add_edge("layer3_ocr", "validation")

workflow.add_conditional_edges("validation", route_after_validation, {
    "classification": "classification",
    "dlq": "dlq",
})

workflow.add_edge("classification", "storage")
workflow.add_edge("storage", END)
workflow.add_edge("dlq", END)

# Compile
app = workflow.compile()
