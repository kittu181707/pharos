# Buyer's structured intake

Transcription of the enclosed project records for the named specialist.

```json
{
  "requirements": [
    {
      "id": "load_bank",
      "item": "load bank",
      "quantity": 1,
      "unit": "lot",
      "evidence": {
        "document": "rfq.txt",
        "page": 1,
        "quote": "Include a firm price for the temporary 2 MW load bank and cables."
      }
    }
  ],
  "bids": [
    {
      "vendor": "Fenwick Works",
      "currency": "USD",
      "quoted_subtotal": 0,
      "subtotal_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Base bid subtotal USD 0.00."
      },
      "valid_through": "2026-12-22",
      "validity_evidence": {
        "document": "offer-1.txt",
        "page": 1,
        "quote": "Valid through December 22, 2026."
      },
      "lines": [
        {
          "id": "load_bank",
          "status": "excluded",
          "quantity": 1,
          "unit": "lot",
          "extended_price": 0,
          "unit_price": null,
          "evidence": {
            "document": "offer-1.txt",
            "page": 1,
            "quote": "Temporary load bank and cables excluded per our inclusions list."
          }
        }
      ],
      "clauses": []
    }
  ],
  "decision_as_of": "2026-12-08",
  "currency": "USD",
  "allowances": [
    {
      "item_id": "load_bank",
      "amount": 18500,
      "evidence": {
        "document": "estimate.txt",
        "page": 1,
        "quote": "Estimator's budget allowance only for load_bank: USD 18,500."
      }
    }
  ]
}
```
