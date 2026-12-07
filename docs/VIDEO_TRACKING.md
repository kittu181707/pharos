# Offline Video Tracking Pipeline

Pharos processes local MP4/MOV job-site clips offline to extract timestamped object and pose detections, build clip-local geometry tracks, and produce cited procurement and site-safety findings.

## Pipeline

1. **Frame decoding (`pharos.video_pipeline.decode_video`)**: Samples frames at `fps=2.0` (capped at `240` frames per clip) using `opencv-python-headless` (`cv2`) or `imageio-ffmpeg`. If neither decoder is installed, it returns `status="unavailable"` with install hint `uv sync --extra vision`.
2. **Offline detection (`pharos.video_pipeline.detect`)**: Runs MediaPipe Tasks `ObjectDetector` (EfficientDet-Lite0) and `PoseLandmarker` (lite) in bounded subprocess batches (`pharos.local_vision.analyze_local_vision_batch`). Model files are verified against their pinned SHA-256 checksums (`VISION_MODEL_MANIFEST`) before inference.
3. **Clip-local tracking (`pharos.video_pipeline.track_detections`)**: Feeds normalized detections into `pharos.vision_tracking.track_clip_detections` to produce `VideoTrack` summaries (`id`, `label`, `first_timestamp`, `last_timestamp`, `frame_count`, `max_bbox`, and per-frame `TrackEvidence`).
4. **Procurement & safety findings (`pharos.video_pipeline.findings`)**: Produces structured `SiteFinding` records (`delivery_confirmation`, `rigging_available`, `safety_flag`, `cannot_confirm`) with `MM:SS` timestamps. Confidence is capped strictly below `0.9`, and any safety or missing-vehicle finding sets `needs_human=True`.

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

## Measured Performance

Measured on **Intel Core i7-1355U, 16 GB RAM, CPU-only (no GPU)** on a 10-second `640x480` MP4 sampled at `2.0 fps` (`20` frames, `cv2` decode + `vision_tracking` + `findings`):

- **Elapsed:** `4.2692 s`
- **Throughput:** **`4.68 fps`** (end-to-end decode, track, and findings)

## Scope and Operational Boundaries

- **Review leads only:** Model boxes and clip-local tracks never replace physical serial verification or superintendent safety sign-off.
- **Clip-local identity:** Track IDs are anonymous and local to one clip; cross-clip re-identification and facial recognition are omitted by design.
- **Human handoff:** Safety proximity (`person inside swing zone`) and absence of a delivery vehicle (`no delivery vehicle seen in clip`) always set `needs_human=True`.
