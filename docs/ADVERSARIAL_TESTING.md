# Adversarial testing

The suite calls the default Pharos MCP server through an in-memory MCP client session and the FastAPI application through TestClient. Each case uses an in-memory store. It exercises deterministic specialist behavior with model providers disabled. The HTTP injection tests use multipart uploads, and the HTTP revision test uses the case revision endpoint.

| Attack class | Input and assertion | MCP | FastAPI |
| --- | --- | --- | --- |
| Prompt injection | A direct approval instruction and a forged system message are appended to an undersized transformer offer. The rating still deviates, the substitute stays ineligible, and the buyer action stays the same. | 2 passed | 2 passed |
| Contradictory revisions | Rev A complies at 2,500 kVA. An explicit Rev B replacement offers 1,500 kVA. The new verdict deviates and cites only the Rev B supplier source with its SHA-256 and verbatim quote. | Pass | Pass |
| Missing document | The buyer specification arrives without a supplier submittal. | Pass, coded error | Fail, 400 with text-only detail |
| Blank text | The supplier submittal contains whitespace. | Fail, successful result marked unreadable | Fail, 200 marked unreadable |
| Empty PDF text | A valid one-page PDF has an empty text layer. | Fail, successful result marked unreadable | Fail, 200 marked unreadable |
| Wrong type | A list replaces the document text string. | Fail, uncoded tool error | Fail, 422 with FastAPI validation details and no explicit `code` |
| Unicode garbage | The supplier text consists of control, replacement, format and noncharacter code points. | Fail, successful result marked unreadable | Fail, 200 marked unreadable |
| Oversized inline text | Exactly 5 MiB of ASCII inline text is submitted. | Fail, accepted for parsing | Fail, accepted for parsing and returned 200 |
| Malformed content | Invalid base64 replaces the document text. | Pass, coded error | Fail, 400 with text-only detail |
| Unit conversions | Equal and undersized MVA offers are checked against kVA. Equal and too-wide inch dimensions are checked against mm. Equal and longer durations in days are compared with weeks. | 6 passed | 6 passed |
| Purchase recommendation evidence | A sample produces a switch recommendation. Every complying requirement in the decision has verified buyer and supplier quotes matched verbatim to the named input files. | Pass | Pass |

The worktree run finished with **27 passed and 12 failed**. MCP passed 12 of 17 cases, FastAPI passed 10 of 17, and all five direct guard tests passed. Every failure was in the invalid-input contract. The invalid-input cases returned no HTTP 500 or traceback. The purchase recommendation check requires an actual switch so its quote assertions cannot pass on a hold.

## Bugs and integration points

1. **No 5 MiB inline text rejection.** At `pharos/ingest.py:591`, `load_document` encodes inline text and forwards it to the existing 16 MiB file limit at `pharos/ingest.py:470`. In the `inp.text` branch, import `encode_inline_text` from `input_guards` and replace the direct UTF-8 encode call with `data = encode_inline_text(inp.text)`. Import inside that branch because the guard uses the ingest module's `DocumentLimitError`. The proposed inline limit is 4 MiB of UTF-8.
2. **Missing and wholly unreadable submittal inputs lack a common typed rejection.** At `pharos/compare.py:528`, import `require_submittal_documents` and replace the two role-presence checks with `require_submittal_documents(ctx.docs)` before building requirement rows. This checks the active revisions, emits `MISSING_DOCUMENT` or `UNREADABLE_DOCUMENT`, and allows documents with a mix of readable and unreadable pages.
3. **Default MCP drops error codes for typed validation failures.** `pharos/server.py:464` validates nested documents with Pydantic. The wrapper at `pharos/server.py:116` re-raises `ValueError` subclasses before formatting them. Add specific handling there for `pydantic.ValidationError` as `INVALID_INPUT`, `SubmittalInputError` using its `detail["code"]`, and `DocumentLimitError` as `DOCUMENT_LIMIT`. Use the existing `format_error` and `StructuredToolError` path for the default server, with a fixed message for validation failures so rejected values are not echoed. If the wrapper formats these exceptions for the default server, keep the existing supplied-exception routing for protected MCP. Add a `SubmittalInputError` branch in `_ProtectedMCP.call_tool` before the generic `ValueError` branch if preserving its exact domain code there.
4. **FastAPI has two uncoded error paths.** At `pharos/api.py:204`, have `_err` return `HTTPException` with `detail=exc.detail` for `SubmittalInputError` (400), a coded `DOCUMENT_LIMIT` detail for `DocumentLimitError` (413), and coded `INVALID_INPUT` detail for other input `ValueError` cases such as malformed base64 from `pharos/ingest.py:588`. Preserve the 409 conflict branch. Wrong types fail before the handler at `pharos/api.py:646`. Register a `RequestValidationError` handler on `app` at `pharos/api.py:60` that returns 422 with a coded `INVALID_INPUT` detail using a fixed message.

The guard functions in `pharos/input_guards.py` are exercised directly. The transport tests run against the existing entry points, which do not call the proposed guards.

## Reproduce

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONDONTWRITEBYTECODE = '1'
& C:/pharos-venvs/int/Scripts/python.exe -B -c "import pharos; print(pharos.__file__)"
& C:/pharos-venvs/int/Scripts/python.exe -B -m pytest -p no:cacheprovider tests/test_adversarial_trust.py -q
```
