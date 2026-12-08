# Buyer's structured intake

Transcription of the enclosed project records for the named specialist.

```json
{
  "request": {
    "packet": {
      "legal_name": "Moraine Coil Services LLC",
      "packet_source": "Buyer qualification intake",
      "as_of": "2026-12-08",
      "legal": {
        "legal_name": "Moraine Coil Services LLC",
        "registration_id": "OR-817204",
        "jurisdiction": "OR",
        "status": "active",
        "evidence": {
          "document": "registry.txt",
          "page": 1,
          "quote": "Moraine Coil Services LLC | Entity OR-817204 | Oregon | Active."
        }
      },
      "insurance": [
        {
          "coverage": "general_liability",
          "carrier": "Hillcut Mutual",
          "limit": 3000000,
          "currency": "USD",
          "holder": "Moraine Coil Services LLC",
          "expires_on": "2027-06-30",
          "evidence": {
            "document": "current-coi.txt",
            "page": 1,
            "quote": "Moraine Coil Services LLC | GL-4246 | Hillcut Mutual | USD 3,000,000 | expires 2027-06-30."
          }
        }
      ]
    },
    "requirements": {
      "insurance": [
        {
          "coverage": "general_liability",
          "minimum_limit": 2000000,
          "currency": "USD"
        }
      ]
    }
  },
  "selector": {
    "criterion": "insurance"
  }
}
```
