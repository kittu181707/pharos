# Buyer's structured intake

Transcription of the enclosed project records for the named specialist.

```json
{
  "stages": [
    {
      "id": "rig",
      "duration": {
        "value": 2,
        "source": "fragnet.csv, p. 1"
      },
      "depends_on": []
    },
    {
      "id": "cable",
      "duration": {
        "value": 4,
        "source": "fragnet.csv, p. 1"
      },
      "depends_on": []
    },
    {
      "id": "test",
      "duration": {
        "value": 1,
        "source": "fragnet.csv, p. 1"
      },
      "depends_on": [
        "rig",
        "cable"
      ]
    },
    {
      "id": "utility",
      "duration": {
        "value": 2,
        "source": "fragnet.csv, p. 1"
      },
      "depends_on": [
        "test"
      ]
    }
  ]
}
```
