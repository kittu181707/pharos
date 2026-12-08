# Buyer's structured intake

Transcription of the enclosed project records for the named specialist.

```json
{
  "requirements": [
    {
      "id": "switchboard",
      "item": "switchboard",
      "quantity": 1,
      "unit": "each",
      "evidence": {
        "document": "rfq.txt",
        "page": 1,
        "quote": "Base price must be fixed through shipment; no escalation."
      }
    }
  ],
  "bids": [
    {
      "vendor": "Fenwick Works",
      "currency": "USD",
      "quoted_subtotal": 172000,
      "subtotal_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Base bid subtotal USD 172,000.00."
      },
      "valid_through": "2026-12-22",
      "validity_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Valid through December 22, 2026."
      },
      "lines": [
        {
          "id": "switchboard",
          "status": "included",
          "quantity": 1,
          "unit": "each",
          "extended_price": 172000,
          "unit_price": null,
          "evidence": {
            "document": "offer-1.txt",
            "page": 1,
            "quote": "480 V main switchboard, USD 172,000."
          }
        }
      ],
      "clauses": [
        {
          "document": "offer-1.txt",
          "page": 2,
          "quote": "Copper escalation applies at shipment with no cap or adjustment formula."
        }
      ]
    }
  ],
  "decision_as_of": "2026-12-08",
  "currency": "USD"
}
```
