# Offline Video Tracking Pipeline

Pharos processes local MP4/MOV job-site clips offline to extract timestamped object and pose detections, build clip-local geometry tracks, and produce cited procurement and site-safety findings.

## Pipeline

1. **Frame decoding (`pharos.video_pipeline.decode_video`)**: Samples frames at `fps=2.0` (capped at `240` frames per clip) using `opencv-python-headless` (`cv2`) or `imageio-ffmpeg`. If neither decoder is installed, it returns `status="unavailable"` with install hint `uv sync --extra vision`.
2. **Offline detection (`pharos.video_pipeline.detect`)**: Runs MediaPipe Tasks `ObjectDetector` (EfficientDet-Lite0) and `PoseLandmarker` (lite) in bounded subprocess batches (`pharos.local_vision.analyze_local_vision_batch`). Model files are verified against their pinned SHA-256 checksums (`VISION_MODEL_MANIFEST`) before inference.
3. **Clip-local tracking (`pharos.video_pipeline.track_detections`)**: Feeds normalized detections into `pharos.vision_tracking.track_clip_detections` to produce `VideoTrack` summaries (`id`, `label`, `first_timestamp`, `last_timestamp`, `frame_count`, `max_bbox`, and per-frame `TrackEvidence`).
4. **Procurement and site observations (`pharos.video_pipeline.findings`)** produce timestamped `SiteFinding` records. Boxes support `presence_observation` and same-frame `proximity_cue` findings for human review. An unseen truck yields `cannot_confirm`.

## Enable Locally

```sh
uv sync --extra vision
uv run python scripts/fetch_vision_models.py
```

Then set the verified model paths (or pass the manifest):

```sh
export PHAROS_LOCAL_OBJECT_MODEL="$(pwd)/models/vision/efficientdet_lite0.tflite"
export PHAROS_LOCAL_POSE_MODEL="$(pwd)/models/vision/pose_landmarker_lite.task"
```

## Archived Performance

Measured on **Intel Core i7-1355U, 16 GB RAM, CPU-only (no GPU)** on a 10-second `640x480` MP4 sampled at `2.0 fps` (`20` frames, `cv2` decode + `vision_tracking` + `findings`):

- **Elapsed:** `4.2692 s`
- **Throughput:** **`4.68 fps`** (end-to-end decode, track, and findings)

## Scope and Operational Boundaries

- **Review leads only:** Model boxes and clip-local tracks never replace physical serial verification or superintendent safety sign-off.
- **Clip-local identity:** Track IDs are anonymous and local to one clip; cross-clip re-identification and facial recognition are omitted by design.
- **Rigging availability** requires `context.required_capacity_kg` and `context.lift_plan_evidence`. The evidence identifies the clip's `track_id`, confirmed `equipment_id`, `equipment_id_source`, `lift_plan_source`, `confirmed_by`, `planned_capacity_kg`, and `ready: true`. A plan must meet the required capacity.
- **Human handoff** covers capacity and readiness on rigging sightings, delivery identity on equipment sightings, and actual work-zone separation on 2D proximity cues.

## Archived real job-site footage

Three Creative Commons clips from Wikimedia Commons were downloaded to `D:\early-access\site_videos\`, verified by SHA-256 (`eval/video_sources.json`, reproducible via `scripts/fetch_eval_videos.py`), and processed end-to-end at `2.0 fps` with `efficientdet-lite0-int8-v1` + `pose-landmarker-lite-float16-v1` on **Intel Core i7-1355U, 16 GB RAM, CPU-only** (`eval/results/video_tracking_real.json`):

| Clip | Source & License | Tracks Output | Findings | FPS (i7-1355U) |
| --- | --- | --- | --- | ---: |
| `Amazon_warehouse_BHX4_loading_docks_1.webm` (`20.4s`, 41 frames) | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Amazon_warehouse_BHX4_loading_docks_1.webm) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0) (Domdomegg) | `0` tracks | `cannot_confirm`: `no delivery vehicle seen in clip` (`00:00`, `conf=0.5`, `needs_human=True`) | **1.58** |
| `Saint_Petersburg_Post_Office_192290_loading_bay_with_postal_truck.ogv` (`13.56s`, 29 frames) | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Saint_Petersburg_Post_Office_192290_-_loading_bay_with_postal_truck.ogv) · [CC SA 1.0](http://creativecommons.org/licenses/sa/1.0/) (Gone_Postal) | `10` tracks: `truck` (`track-0003`, `0.0s–13.44s`, 29 frames; `track-0006`, `3.84s`, 1 frame) + 8 `car` tracks (`0.0s–13.44s`) | Delivery vehicle tracked continuously (`0` `cannot_confirm` flags) | **1.77** |
| `Coin-de-Terre_4_construction-08.webm` (`13.88s`, 29 frames) | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Coin-de-Terre_4,_construction-08.webm) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0) (MHM55) | `0` tracks | `cannot_confirm`: `no delivery vehicle seen in clip` (`00:00`, `conf=0.5`, `needs_human=True`) | **1.99** |

**Sample finding (`warehouse_loading_docks`, timestamp `00:00`):**
```json
{
  "kind": "cannot_confirm",
  "summary": "no delivery vehicle seen in clip",
  "timestamps": ["00:00"],
  "track_ids": [],
  "confidence": 0.5,
  "needs_human": true
}
```

**Honest detector behavior:** On the street-level loading bay clip (`loading_bay_truck`), `efficientdet-lite0-int8-v1` detected and `vision_tracking.py` continuously tracked the `truck` across all `29/29` frames (`0.0s -> 13.44s`) alongside `car` tracks. On the distant aerial warehouse dock clip and the tower-crane clip, COCO-80 `efficientdet-lite0-int8-v1` (which does not include `crane` or `forklift` classes and withholds low-confidence/small boxes) emitted `0` tracks, so Pharos abstained with `cannot_confirm` and `needs_human=True` rather than fabricating labels.

