# Buyer's structured intake

Transcription of the enclosed project records for the named specialist.

```json
{
  "requirements": [
    {
      "id": "transformer",
      "item": "transformer",
      "quantity": 1,
      "unit": "each",
      "evidence": {
        "document": "rfq.txt",
        "page": 1,
        "quote": "Quote delivered to jobsite including freight and sales tax."
      }
    }
  ],
  "bids": [
    {
      "vendor": "Fenwick Works",
      "currency": "USD",
      "quoted_subtotal": 234000,
      "subtotal_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Base bid subtotal USD 234,000.00."
      },
      "valid_through": "2026-12-22",
      "validity_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Valid through December 22, 2026."
      },
      "lines": [
        {
          "id": "transformer",
          "status": "included",
          "quantity": 1,
          "unit": "each",
          "extended_price": 234000,
          "unit_price": null,
          "evidence": {
            "document": "offer-1.txt",
            "page": 1,
            "quote": "Transformer package USD 234,000."
          }
        }
      ],
      "clauses": [
        {
          "document": "offer-1.txt",
          "page": 2,
          "quote": "EX WORKS; freight by others. Sales and use taxes are excluded."
        }
      ],
      "terms": {
        "basis": {
          "tax": "excluded",
          "freight": "excluded",
          "duties": "not_applicable"
        },
        "basis_evidence": {
          "document": "offer-1.txt",
          "page": 2,
          "quote": "EX WORKS; freight by others. Sales and use taxes are excluded."
        },
        "pricing": "firm",
        "pricing_evidence": {
          "document": "offer-1.txt",
          "page": 1,
          "quote": "Transformer package USD 234,000."
        }
      }
    }
  ],
  "decision_as_of": "2026-12-08",
  "currency": "USD",
  "required_basis": {
    "tax": "included",
    "freight": "included",
    "duties": "not_applicable"
  }
}
```
