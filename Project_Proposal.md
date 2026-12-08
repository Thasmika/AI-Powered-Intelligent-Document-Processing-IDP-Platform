# Project Proposal: AI-Powered Intelligent Document Processing (IDP) Platform

## 1. Executive Summary
EFL Global handles a massive volume of warehouse operations, generating thousands of physical documents (Gate Passes, Invoices, Packing Lists, Customs Declarations, etc.) daily. The manual processing, sorting, and data entry of these documents into digital systems is time-consuming, error-prone, and creates operational bottlenecks. 

This proposal outlines the development and deployment of an **AI-Powered Intelligent Document Processing (IDP) Platform**. The proposed system leverages state-of-the-art Artificial Intelligence, Optical Character Recognition (OCR), and Computer Vision to automatically ingest, classify, extract, and structure physical documents scanned at the warehouse into a fully searchable, automated digital repository.

## 2. Problem Statement
Currently, warehouse personnel scan physical gate passes and associated documentation. These documents are often lumped together into large, unclassified PDF files. The challenges include:
*   **Manual Data Entry:** Staff must manually read PDFs to enter Container Numbers, Gate Pass IDs, and GRN numbers into the WMS/ERP.
*   **Poor Document Retrieval:** Documents are saved with generic scanner timestamps (e.g., `2026-08-17 (1).pdf`), making it nearly impossible to find a specific Gate Pass later.
*   **Inefficiency and Bottlenecks:** The time spent processing paperwork delays cargo movement and increases administrative overhead.

## 3. Proposed Solution
The IDP Platform acts as an invisible, intelligent bridge between the physical warehouse scanner and the central data grid. 

### Key Capabilities:
1.  **Automated Ingestion (Scanner Integration):** A lightweight `.bat` script (batch server) is deployed on the physical warehouse scanner PCs. The moment a warehouse worker scans a document, this script securely and instantly transmits the PDF payload from the local machine directly to the cloud-hosted AI platform for processing.
2.  **Intelligent Splitting:** A LangGraph-powered AI workflow splits massive batch PDFs into logical, individual document groups based on structural boundaries.
3.  **Advanced Barcode & QR Extraction:** The system uses robust decoding to instantly capture Gate Pass IDs and Container Numbers directly from document barcodes.
4.  **AI Vision & OCR Fallback:** If barcodes are unreadable, the system uses Llama 3.2 Vision models to contextually "read" the document and extract necessary fields (Date/Time, Customer, Supplier, Destination Location).
5.  **Smart Classification:** Documents are automatically classified into categories (e.g., Gate Pass, Invoice, Bill of Lading).
6.  **Structured Storage & Dashboard:** Files are automatically renamed and moved into pristine, organized folders (e.g., `efl_documents/730136/01_GatePass.pdf`). A real-time WebSocket dashboard provides a Master Data Grid for management to view document status instantly.

## 4. Technical Architecture
The system is built on a modern, highly scalable tech stack:
*   **Warehouse Edge Integration:** A localized `.bat` client script that seamlessly binds the physical on-premises scanner hardware to the cloud platform via HTTP.
*   **Backend:** FastAPI (Python) for high-performance, asynchronous API routing and WebSocket management.
*   **AI Engine:** LangGraph for stateful agent workflows, Groq for ultra-fast LLM/Vision inference, and PyMuPDF/OpenCV for document manipulation.
*   **Storage & Persistence:** SQLite for local metadata indexing, with seamless integration ready for Azure Blob Storage for enterprise cloud archiving.
*   **Frontend:** A vanilla HTML/JS/TailwindCSS dashboard ensuring lightweight deployment and lightning-fast responsiveness.

## 5. AI Processing Workflow

The core intelligence of the platform is orchestrated as a stateful LangGraph workflow, ensuring resilient, step-by-step processing of each document bundle.

```mermaid
graph TD
    A[Intake Agent<br>Receives Scanner PDF] --> B[Splitter Agent<br>Splits PDF by Boundaries]
    B --> C[Layer 1: QR ID Agent<br>Extracts Gate Pass No]
    C --> D[Layer 2: QR Details Agent<br>Extracts Container No & Details]
    D -- Success --> F[Validation Agent]
    D -- Fails --> E[Layer 3: AI Vision Fallback<br>Extracts Missing Details]
    E --> F
    F --> G[Classification Agent<br>Identifies Document Types]
    G --> H[Folder Engine<br>Creates Folder & Renames Files]
    H --> I[Master Data Grid<br>Database & Dashboard Updated]
```

## 6. Return on Investment (ROI) & Business Value
*   **10x Faster Processing:** Documents are processed, classified, and filed within seconds of being scanned.
*   **Zero Manual Filing:** Eliminates the need for administrative staff to rename and organize files manually.
*   **Real-Time Visibility:** Warehouse managers can search for any Gate Pass or Container instantly via the dashboard.
*   **Scalability:** The architecture is designed to handle peak warehouse loads with built-in retry mechanisms and dead-letter queues (DLQ) for exceptions.

## 7. Implementation Phases
*   **Phase 1: Core Pipeline (Completed)** - Barcode extraction, PDF splitting, folder generation, and basic routing.
*   **Phase 2: AI & OCR Enhancement (In Progress)** - Integration of Vision models for unstructured document reading and fallback handling.
*   **Phase 3: UI/UX & Dashboard (In Progress)** - Real-time Master Data Grid and Chat-with-Data capabilities.
*   **Phase 4: Enterprise Integration (Future)** - Direct API connections to EFL Global's core WMS/ERP systems and deployment to Azure.

## 8. Conclusion
The AI-Powered IDP platform represents a significant leap forward in warehouse digitization for EFL Global. By automating the most tedious parts of document handling, the company can redirect human capital to higher-value tasks, reduce administrative errors, and vastly improve operational throughput.
