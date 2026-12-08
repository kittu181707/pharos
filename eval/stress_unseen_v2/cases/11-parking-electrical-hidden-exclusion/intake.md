# Buyer's structured intake

Transcription of the enclosed project records for the named specialist.

```json
{
  "requirements": [
    {
      "id": "startup",
      "item": "startup",
      "quantity": 1,
      "unit": "lot",
      "evidence": {
        "document": "rfq.txt",
        "page": 1,
        "quote": "Include startup and relay injection testing in base."
      }
    }
  ],
  "bids": [
    {
      "vendor": "Fenwick Works",
      "currency": "USD",
      "quoted_subtotal": 12800,
      "subtotal_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Base bid subtotal USD 12,800.00."
      },
      "valid_through": "2026-12-22",
      "validity_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Valid through December 22, 2026."
      },
      "lines": [
        {
          "id": "startup",
          "status": "included",
          "quantity": 1,
          "unit": "lot",
          "extended_price": 12800,
          "unit_price": null,
          "evidence": {
            "document": "offer-1.txt",
            "page": 1,
            "quote": "Startup and testing package, USD 12,800."
          }
        }
      ],
      "clauses": [
        {
          "document": "offer-1.txt",
          "page": 2,
          "quote": "The price excludes startup of protection relays."
        }
      ]
    }
  ],
  "decision_as_of": "2026-12-08",
  "currency": "USD"
}
```
