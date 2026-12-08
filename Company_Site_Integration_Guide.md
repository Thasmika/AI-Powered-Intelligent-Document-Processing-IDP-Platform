# Integration Details for IDP Gate Pass Deep-Link Viewer

We have deployed the new Intelligent Document Processing (IDP) deep-link viewer. You can now link directly to the sequenced documents and extracted metadata for any specific Gate Pass from the company website.

Here are the integration details:

## 1. URL Structure
The viewer is a standalone page hosted on the IDP server. To open a specific Gate Pass, append the Gate Pass number to the `gp` query parameter in the URL:

**Base URL Format:**
`https://idp.efl3plofc.com/gatepass-viewer.html?[GATE_PASS_NUMBER]`

**Example URL:**
`https://idp.efl3plofc.com/gatepass-viewer.html?721088`
*(Note: The system supports only the direct `[GATE_PASS_NUMBER]` format).*

## 2. HTML Integration Example
You should implement this as a standard hyperlink on your Data Grids or Gate Pass list pages. We strongly recommend opening this in a new tab (`target="_blank"`) so users do not lose their place in the main company portal.

```html
<!-- Example for a standard link -->
<a href="https://idp.efl3plofc.com/gatepass-viewer.html?721088" target="_blank" class="btn-view">
    View Documents
</a>
```

## 3. Expected Behavior
*   **Valid Gate Passes**: The URL will open a secure workspace displaying the Container Number, Status, Destination, extracted metadata, and a sequenced list of PDF files (Gate Pass, Invoice, Packing List, etc.). The user can view the PDFs in an inline modal or download them directly.
*   **Invalid/Processing Gate Passes**: If the Gate Pass ID does not exist yet (or has a typo), the page gracefully falls back to a branded "Not Found" error state, letting the user know the documents are unavailable or still processing.
*   **Permissions/CORS**: The page handles its own API calls internally and is pre-configured to allow framing and cross-origin access if you ever decide to embed it inside an `<iframe>` instead of a new tab.

Please let me know if you need any test Gate Pass numbers to verify the implementation on your end!
