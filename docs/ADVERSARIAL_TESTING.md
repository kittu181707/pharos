# Adversarial testing

The suite calls the default Pharos MCP server through an in-memory MCP client session and the FastAPI application through TestClient. Each case uses an in-memory store. It exercises deterministic specialist behavior with model providers disabled. The HTTP injection tests use multipart uploads, and the HTTP revision test uses the case revision endpoint.

| Attack class | Input and assertion | MCP | FastAPI |
| --- | --- | --- | --- |
| Prompt injection | A direct approval instruction and a forged system message are appended to an undersized transformer offer. The rating still deviates, the substitute stays ineligible, and the buyer action stays the same. | 2 passed | 2 passed |
| Contradictory revisions | Rev A complies at 2,500 kVA. An explicit Rev B replacement offers 1,500 kVA. The new verdict deviates and cites only the Rev B supplier source with its SHA-256 and verbatim quote. | Pass | Pass |
| Missing document | The buyer specification arrives without a supplier submittal. | `MISSING_DOCUMENT` | 400, `MISSING_DOCUMENT` |
| Blank text | The supplier submittal contains whitespace. | `UNREADABLE_DOCUMENT` | 400, `UNREADABLE_DOCUMENT` |
| Empty PDF text | A valid one-page PDF has an empty text layer. | `UNREADABLE_DOCUMENT` | 400, `UNREADABLE_DOCUMENT` |
| Wrong type | A list replaces the document text string. | `INVALID_INPUT` | 422, `INVALID_INPUT` |
| Unicode garbage | The supplier text consists of control, replacement, format and noncharacter code points. | `UNREADABLE_DOCUMENT` | 400, `UNREADABLE_DOCUMENT` |
| Oversized inline text | Exactly 5 MiB of ASCII inline text is submitted. | `DOCUMENT_LIMIT` | 413, `DOCUMENT_LIMIT` |
| Malformed content | Invalid base64 replaces the document text. | `INVALID_INPUT` | 400, `INVALID_INPUT` |
| Unit conversions | Equal and undersized MVA offers are checked against kVA. Equal and too-wide inch dimensions are checked against mm. Equal and longer durations in days are compared with weeks. | 6 passed | 6 passed |
| Purchase recommendation evidence | A sample produces a switch recommendation. Every complying requirement in the decision has verified buyer and supplier quotes matched verbatim to the named input files. | Pass | Pass |

The archived run passed **39 of 39 cases**, including all 17 MCP cases, all 17 FastAPI cases and all five direct guard tests. Every invalid-input case produced a coded tool error or an HTTP 4xx response. The purchase recommendation check requires an actual switch and verifies the cited text against the supplied documents.

## Input guards

- `load_document` enforces a 4 MiB UTF-8 limit on inline text before parsing.
- `check_submittal` requires at least one readable page in each active specification and supplier submittal. Documents with mixed page quality remain eligible for review.
- Default MCP reports typed input errors through its tool error envelope. FastAPI returns codes in the JSON `detail` object. Both use fixed messages for schema-validation failures.

## Reproduce

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONDONTWRITEBYTECODE = '1'
& C:/pharos-venvs/int/Scripts/python.exe -B -c "import pharos; print(pharos.__file__)"
& C:/pharos-venvs/int/Scripts/python.exe -B -m pytest -p no:cacheprovider tests/test_adversarial_trust.py -q
```
