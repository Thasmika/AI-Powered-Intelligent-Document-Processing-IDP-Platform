# EFL IDP — External Gate Pass API

Look up a warehouse Gate Pass by number and get its details and the scanned PDF document.

## Authentication

Every request must send the API key in a header:

```
X-API-Key: efl_live_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

Keep the key secret (server-side only — do not put it in public web pages).

## 1. Get Gate Pass details

```
GET http://<server>:<port>/api/v1/external/gatepass/{gate_pass_no}
```

`gate_pass_no` accepts `730136` or `GP-730136`.

Example:

```bash
curl -H "X-API-Key: <KEY>" http://<server>:<port>/api/v1/external/gatepass/730136
```

Response (200):

```json
{
  "gate_pass_no": "730136",
  "container_no": "...",
  "status": "COMPLETED",
  "warehouse": "Kandana",
  "doc_direction": "OUT",
  "doc_type": "GDN",
  "doc_number": "GDN0000012491",
  "doc_date": "2026-11-10",
  "customer": "...",
  "vehicle_no": "...",
  "po_numbers": ["..."],
  "metadata": { },
  "processed_at": "2026-11-10T08:15:22+00:00",
  "document": {
    "available": true,
    "url": "http://<server>:<port>/api/v1/external/gatepass/730136/document"
  }
}
```

## 2. Get the Gate Pass document (PDF)

```
GET http://<server>:<port>/api/v1/external/gatepass/{gate_pass_no}/document
GET .../document?download=true      (force file download)
```

```bash
curl -H "X-API-Key: <KEY>" -o 730136.pdf http://<server>:<port>/api/v1/external/gatepass/730136/document
```

## Errors

| Code | Meaning |
|------|---------|
| 401  | Missing, invalid or revoked API key |
| 404  | Gate Pass not found, or no PDF filed yet |

---

## For administrators: managing keys

Create a key (printed once — copy it):

```bash
python scripts/create_api_key.py "Supervisor System"
python scripts/create_api_key.py "Kandana Portal" --warehouse Kandana   # limited to one warehouse
```

Or via the API with an admin login token:

```
POST   /api/v1/auth/api-keys        {"name": "Supervisor System", "warehouse": "ALL"}
GET    /api/v1/auth/api-keys        list keys (+ last used time)
DELETE /api/v1/auth/api-keys/{id}   revoke a key
```
