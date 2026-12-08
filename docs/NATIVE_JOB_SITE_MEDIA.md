# Native jobsite media

Pharos transcribes bounded English recordings and returns source-linked
visual evidence from photos and short videos. Processing stays inside the Pharos machine. The tool
does not save the media or call an external speech or video API. Model API
fees are zero; local compute and hosting still cost money. Machine text
is for review, not a verified statement or an engineering input.

| Input | Processing |
| --- | --- |
| Audio | PCM WAV, MP3, WebM/Opus, and audio-only AAC in M4A/MP4, up to 30 seconds. AAC needs a Linux FFmpeg build with the `fd:` protocol. Use digest-verified Whisper base.en for the stronger English profile, tiny.en for a smaller runtime, or explicitly select PocketSphinx 5.0.4 as a lightweight option. Each returns timestamped review text, not word timing or identity. |
| Photo | PNG or JPEG; English Tesseract text boxes, generic object boxes, and optional body landmarks with no face points. A bounded cardinal-rotation OCR fallback remaps boxes to the original displayed coordinates. Up to four caller-selected text regions help isolate small labels on busy backgrounds. |
| Video | Self-contained MP4/MOV (H.264), WebM (VP8/VP9), or IVF (VP8). The timeline returns up to eight samples; the opt-in tracking profile returns up to sixteen on clips up to six seconds. Both report exact source timestamps, decoded indices and frame digests. |

Video bounds: 8 MB and 1280×720. Selected-frame mode stays within the first 12
reachable frames; timeline mode samples across the short clip within its budget.
IVF has lower limits. Non-fast-start MP4/MOV requires FFmpeg/FFprobe with
`fd:` support on Linux; fast-start MP4 is the compatibility option.
Remote camera URLs, external tracks, arbitrary codecs, and extraction of an
audio track from an uploaded video are not supported. Browser capture runs
below as stand-alone recording segments, not as an unbounded media stream.
Unsupported input, silence and missing dependencies return explicit statuses.
Tracks are estimated from boxes and timing, not continuous tracking or
person identification, and reset or withhold IDs after ambiguous crossings
or long gaps. Strong visual discontinuities (which can include lighting
changes) split tracks; geometry alone cannot prove identity between frames.
Coverage reports the longest observed sample gap. Combined-mode poses
require a uniquely corroborating person box and enough reliable body joints.
Very small detections and poses that cannot be matched are counted as withheld,
not counted as proof of absence.
No conclusions about worker actions, fitness, PPE, or safe equipment
operation are inferred. Confirm every measurement and commitment against
the original media.

## Use the workbench

Open **Jobsite media** in the Pharos workbench. You can analyze a stored photo,
audio file, or supported video, or use **Start live capture** with **Camera
only**, **Microphone only**, or **Camera and microphone**. Start only with the
consent of people being recorded. Use a supported browser on localhost for
local processing, or open the private workbench over HTTPS and supply its
API bearer credential. The public demo does not have native media enabled.
The browser requests only the devices needed by the selected capture mode.

Live camera preview is immediate. Analysis arrives separately after Pharos
receives each four-second segment; it is not a live bounding-box overlay on the
camera preview. Camera and microphone segments are separate evidence, with
source-relative timestamps, not synchronized measurements across the two
tracks. Choose **Faster timeline** or **Dense anonymous tracking** for video.
Anonymous IDs reset on every video segment; a repeated label in a
later segment does not refer to the same person. When a result is delayed or
coverage is missing, inspect the original rather than filling gaps from the
previous segment. Use **Play or inspect original** to verify the exact
processed clip; originals stay only in this tab’s latest eight review results.
Slow analysis pauses capture instead of accumulating an unbounded queue;
the workbench discloses approximate gaps. Stop
capture when you're done. The tab also stops recording when hidden or closed,
or when the two-minute session limit is reached. This is a human review
workflow, not a safety monitor or a source of automatic procurement decisions.

Chrome/Chromium testing uses the browser's real MediaRecorder and team-authored sample
devices. Live video needs a browser that can record VP8/VP9 WebM. Live mic
can use WebM/Opus or the separately validated AAC audio format when both
browser and profile support it. If there is no compatible recorder, use
file upload. API format support alone does not establish phone compatibility.
For troubleshooting, see the [browser recording format API](https://developer.mozilla.org/en-US/docs/Web/API/MediaRecorder/isTypeSupported_static)
and [camera and microphone permission requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).

## Local

On Linux, install FFmpeg/FFprobe, prlimit, and optionally English Tesseract.
Provision the Python environment while connected:

```sh
uv sync --locked --extra media --extra media-vision
# From a source checkout; prebuilt UI assets otherwise ship in the release.
make ui
PHAROS_NATIVE_MEDIA=local ./run.sh
```

For local MCP stdio, set `PHAROS_NATIVE_MEDIA=local` and run
`uv run --locked --extra media --extra media-vision pharos-mcp`. Local REST accepts a direct
same-origin loopback request. The legacy unauthenticated MCP HTTP server
never registers the media tool.

Provision these assets once; inference never downloads them:

- Set `PHAROS_LOCAL_OBJECT_MODEL` and `PHAROS_LOCAL_POSE_MODEL` to absolute
  paths for the [published EfficientDet Lite0 and Pose Landmarker Lite models](https://developers.google.com/edge/mediapipe/solutions/vision).
  The accepted assets and SHA-256 pins are defined in `pharos/local_vision.py`.
  The detector covers generic COCO categories, not procurement-specific labels.
- Build a compatible CPU-only `whisper-cli` from
  [whisper.cpp v1.9.6](https://github.com/ggml-org/whisper.cpp/tree/v1.9.6)
  (commit `96ec4d9823e9d0211944172da35f9f29134af990`). Set
  `PHAROS_NATIVE_SPEECH=whisper` and absolute `PHAROS_WHISPER_CLI` and
  `PHAROS_WHISPER_MODEL` paths, with `PHAROS_WHISPER_CLI_SHA256` and
  `PHAROS_WHISPER_MODEL_SHA256`. For a higher-fidelity CPU model use the pinned
  [base.en weights](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.en.bin)
  (SHA-256 `a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002`).
  Optional tiny.en and small.en q5_1 weights are digest-pinned in
  `pharos/whisper_speech.py`. Keep base.en for the default live setup:
  the small.en q5_1 profile is experimental and slower.
  Keep the files operator-owned and immutable while the service is running.
  A missing or mismatched configured engine reports unavailable rather than
  switching engines silently.

## Private cloud

The same code and model run on a private Linux container host. The separate
`compose.media.yaml` profile builds the native-media image, binds both host
ports to loopback, runs non-root and uses the existing REST and MCP bearer
boundaries. Use an x86-64 Linux host. Mount the operator asset directory
read-only using `PHAROS_MEDIA_ASSET_DIR`, naming the two vision files
`efficientdet_lite0.tflite` and `pose_landmarker_lite.task`, and the speech
files `whisper-cli` and `whisper.en.bin`. Supply the two speech hashes.
Provision separate API/MCP secrets and explicit MCP Host values
out of band, then run `docker compose -f compose.media.yaml up --build -d`
behind a trusted TLS proxy with appropriate request and egress limits.
Serve the workbench and its API on a single origin. Preserve the original
Host and pass the Authorization header through, and configure Uvicorn's
trusted proxy addresses via `PHAROS_MEDIA_FORWARDED_ALLOW_IPS` so it sees
the original HTTPS scheme (never trust forwarded addresses from arbitrary
clients). Allow same-origin camera and microphone permissions on the workbench. Ensure the proxy can carry the base64 JSON (up to about
10.2 MiB including encoding), with a body limit and timeout sized for the
slowest enabled inference option. Do not record request bodies, credentials,
or transcriptions in proxy logs. Apply a restrictive egress policy to the
inference host; asset provisioning is separate from inference.
See [SQLite operations and private HTTP](SQLITE_OPERATIONS.md) and [Private deployment](PRIVATE_DEPLOYMENT.md).
Do not enable this on the public Vercel demo, which does not provision the
native binaries. An already provisioned host does not need network access
for inference. This profile does not prove a live deployment or production
throughput.

## Call contract

REST: `POST /api/tools/ingest-jobsite-media` with
`{"media":{"kind":"audio_file","filename":"notes.wav","content_base64":"…"}}`.
For video use `kind: "video_file"`, a filename, base64 clip bytes, and
`analysis: "timeline"` or the denser `analysis: "tracking"`.
For bounded camera WebM clips without a duration field, the decoder may
derive a duration from the observed video packet span. The response names
the duration source. If a usable span cannot be established, dense tracking
fails closed; try timeline mode or a shorter, finalized clip. On high-resolution tracking inputs the sampled PNGs may be resized
while the original dimensions and timestamps remain available. The default `selected_frame` preserves the narrow
previous contract. For photo use `kind: "photo"`. Enable
`include_annotated_preview: true` to receive a small JPEG overlay with its
own SHA-256, separate from the source pixels. Coordinates are normalized
left, top, right, bottom; `text_regions` on photos uses the same convention.
Workbench availability and coarse provisioning are exposed by
`GET /api/media/capabilities`. This is not a model digest or inference health
check. The private profile requires a bearer token for this request, too.
MCP tool `ingest_jobsite_media` takes the same
object inside `request`. Hosted calls need the corresponding bearer key.
See the `schemas/native_media_*.schema.json` contracts.

```sh
uv run --locked --extra media pytest -q tests/test_local_speech.py tests/test_video_frames.py tests/test_native_media_transports.py
```

## Archived speech trade-off

The exact paired team-authored sample inputs and outputs are in
`eval/results/native-speech-comparison.json`; use
`eval/native_speech_comparison.py --help` to reproduce. On the same 45
normalized words across six clean sample phrases, PocketSphinx had 12
errors (26.7%), tiny.en 8 (17.8%), and base.en 5 (11.1%). Median local call
times were 0.78, 1.04, and 2.00 seconds respectively. On one separately
scored noisy sample phrase, PocketSphinx made 4 errors per 8 reference
words and the two Whisper profiles made 0. Base.en still misread technical
words, including “rigging.” These are small controlled tests, not measured
accuracy on real crews, accents or jobsite conditions.

## Archived media stress results and limits

- The seeded box-only benchmark in `eval/results/native-tracking-stress.json`
  ran 96 sample clips against the previous and current tracker.
  Fully preserved similar parallel tracks improved from 8/48 to 48/48;
  inappropriate carryovers when an object left and another appeared at a
  frame edge fell from 24 to zero. Both revisions withheld IDs on all 24
  ambiguous crossings in that benchmark. Regression fixtures also cover
  irregular cadence and sparse crossings that originally fragmented or
  swapped tracks. These inputs are boxes, so this is not detector accuracy.
- A pinned-model clip constructed from an actual pose fixture kept one
  anonymous track across 8 timeline samples and 16 tracking samples.
  The biggest sample gap decreased from 250 ms to about 167 ms. Local
  end-to-end latency rose from about 3.9 to 7.0 seconds on that two-second
  test clip. There is no guarantee of continuous coverage.
- Stressed pinned vision suppressed a collapsed pose on a partly covered
  person and a tiny false airplane box. This deliberately trades away some
  recall on distant subjects. The tested OCR fallback recovered all seven
  expected tokens from each 90°, 180°, and 270° version of a sample
  equipment label, while preserving boxes in the original coordinates.
- The separate 12-clip speech recheck in `eval/results/native-speech-stress.json`
  fixed a source-time bug for long exact leading digital silence. It did not
  improve normalized word error (7/38 on seven sample speech clips).
  Neither revision produced a transcript on the five non-speech controls.
  The local decoder does not infer silence from low volume; key numbers
  and commitments still require human readback.

- Across 1,000 generated box clips in two independent seeds, complete
  fast-motion tracks increased from 75/250 to 238/250; false continuations
  onto a replacement box after a missed detection fell from 250/250 to 0.
  Genuine moving-occlusion continuity stayed 213/250. This measures
  association given boxes, not end-to-end camera detection or identity.
  See `eval/results/native-tracking-occlusion*.json`.
- The browser harness (`eval/native_live_browser.py`) exercises the built
  workbench, real Chromium codecs, pinned vision and speech models, and
  localhost HTTP and authenticated HTTPS. It uses authorized fixtures
  and sample devices, not an external production camera.
  It validates source digests, review-only outputs, capture permissions,
  original playback and device release. See `eval/results/native-live-browser.json`.
- The paired stress test (`eval/results/native-speech-model-profiles.json`)
  found that small.en q5_1 reduced normalized sample word errors from
  7/38 to 5/38, but preserved fewer critical phrases (4/5 versus 5/5),
  took roughly four times longer, and exceeded its CPU budget on a human
  recording that base.en transcribed accurately. Keep base.en and read
  back every segment. In a browser capture even base.en omitted the
  number from a sample measurement; no critical phrase is authoritative.
- A single digest-verified vision worker now handles a dense 16-frame batch.
  In a fixed 16-frame A/B run the median vision-worker time fell from
  6.08 s to 3.61 s, with identical outputs. This excludes decoding, OCR,
  and UI delays; it is not a real-time or production capacity claim.
  See `eval/results/native-vision-batch.json`.

## Media in decisions (opt-in)

Raw JPEG/PNG uploads through `ingest_jobsite_media` now return `nameplate_facts`
from the local OCR output. The workbench shows the parsed fields beside the OCR
quote. Each fact names the image and its SHA-256, and requires human review.
On December 8, a real Tesseract pass in a network-disabled Docker container
read a team-generated nameplate JPEG and returned **1,500 kVA** and **5.5%**
impedance as unverified fields. No pre-filled OCR text was supplied.

`pharos/site_media_bridge.py` turns job-site media into cited records that the
recovery decision can use. Pass `site_media` on `CaseInput` (or
`project_facts["site_media"]`); with no media the decision path and every output
are unchanged.

```json
{"photos": [{"photo_id": "IMG_0412", "file": "IMG_0412.jpg", "ocr_text": "...", "region": {"x": 10, "y": 20, "w": 300, "h": 120}, "confidence": 0.9}],
 "transcripts": [{"file": "walkthrough.vtt", "text": "WEBVTT ..."}]}
```

- Nameplate text (from the OCR stage) becomes facts: kVA, primary and secondary
  voltage, impedance %Z, serial, model and manufacturer. Each carries the photo
  id/file, region, OCR quote and confidence.
- A VTT, SRT or `[mm:ss]` transcript becomes door width/height, ceiling
  clearance and observed blockers, each cited to its timestamp and quote.
- Facts enter the decision as evidence with role `site_media` (unverified).
  A nameplate value that differs from the accepted submittal, or a measured door
  that differs from the logistics document, yields a `needs_engineer` finding
  citing both sources. Media never overrides a document. A measured door that
  the unit cannot pass, where no document states the door, is a `conclusive`
  finding flagged for re-measurement.
- `ingest_site_media(request)` returns the structured records on their own, for
  an MCP tool wrapper.

## Real recordings

In the archived audio run, four 30-second public-domain U.S. government clips from Wikimedia Commons (16 kHz mono WAV, extracted via FFmpeg and verified by SHA-256 in `eval/audio_sources.json` / `scripts/fetch_eval_audio.py`) were transcribed locally with `whisper.cpp` (`pywhispercpp` `ggml-base.en` via `scripts/fetch_whisper_model.py`, SHA-256 `a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002`) and passed through `pharos/multimodal.py` `ingest_jobsite_audio` on Intel Core i7-1355U (CPU-only). Full results are recorded in `eval/results/audio_real.json`.

| Clip | Source & license | Segments | RTF (i7-1355U) | Facts / findings |
| --- | --- | ---: | ---: | --- |
| `miller_park_crane.wav` | Wikimedia Commons (Public domain, OSHA) | 2 | 0.2825 | 0 facts, 0 findings (2 `needs_human`) |
| `hurricane_electrical_safety.wav` | Wikimedia Commons (Public domain, CDC) | 6 | 0.1963 | 0 facts, 1 finding (`site_constraint`, 5 `needs_human`) |
| `smart_grid_doe.wav` | Wikimedia Commons (Public domain, DOE) | 5 | 0.1583 | 0 facts, 0 findings (5 `needs_human`) |
| `usace_lock_dam.wav` | Wikimedia Commons (Public domain, USACE) | 12 | 0.3357 | 0 facts, 0 findings (12 `needs_human`) |

Because these general public-information narrations do not read transformer nameplate kVA, impedance, or doorway dimensions aloud, Pharos cleanly surfaces unclassifiable speech segments in `needs_human` rather than fabricating equipment facts.

**Sample cited finding (`hurricane_electrical_safety.wav`, `00:04–00:09`):**
- Category: `site_constraint` (confidence `0.88`)
- Verbatim quote: `"Power outages and flooding can cause electrical hazards. Never touch a down"`
