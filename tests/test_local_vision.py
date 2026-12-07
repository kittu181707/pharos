"""Optional CPU vision never fabricates detections or inherits app credentials."""
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as Box

import pytest
from PIL import Image, ImageDraw, ImageOps

from pharos import local_vision as vision

POSE_FIXTURE_SHA = "c8a830ed683c0276d713dd5aeda28f415f10cd6291972084a40d0d8b934ed62b"


def _png(width=40, height=30):
    output = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(output, format="PNG")
    return output.getvalue()


def test_unconfigured_worker_never_fakes_objects_or_poses(monkeypatch):
    monkeypatch.delenv(vision.OBJECT_MODEL.environment, raising=False)
    monkeypatch.delenv(vision.POSE_MODEL.environment, raising=False)
    result = vision.analyze_local_vision(_png(), estimate_pose=False)
    assert result["image"] is None
    assert result["objects"] == [] and result["poses"] == []
    assert result["engines"]["object_detection"]["status"] == "not_configured"
    assert result["engines"]["body_pose"]["status"] == "not_requested"


@pytest.mark.parametrize("images", [
    [],
    [b"x"] * (vision.MAX_FRAMES + 1),
    [b""],
    [b"x" * (vision.MAX_IMAGE_BYTES + 1)],
    [b"x" * vision.MAX_IMAGE_BYTES] * 3,
])
def test_batch_bounds_apply_before_starting_inference(images):
    with pytest.raises(ValueError):
        vision.analyze_local_vision_batch(images)


def test_worker_has_allowlisted_env_framed_inputs_and_one_total_timeout(monkeypatch, tmp_path):
    for key in ("PHAROS_API_TOKEN_DIGESTS", "PHAROS_MCP_TOKENS", "OPENAI_API_KEY", "HTTPS_PROXY", "PYTHONPATH"):
        monkeypatch.setenv(key, "test-secret")
    monkeypatch.setenv(vision.OBJECT_MODEL.environment, str(tmp_path / "object.tflite"))
    monkeypatch.delenv(vision.POSE_MODEL.environment, raising=False)
    launches = []
    a, b = _png(), b"unreadable"

    def run(cmd, **kw):
        launches.append((cmd, kw))
        assert not {"PHAROS_API_TOKEN_DIGESTS", "PHAROS_MCP_TOKENS", "OPENAI_API_KEY", "HTTPS_PROXY", "PYTHONPATH"} & kw["env"].keys()
        assert kw["env"][vision.OBJECT_MODEL.environment] == str(tmp_path / "object.tflite")
        assert cmd[1] == "-I" and cmd[-1] == "--worker"
        assert kw["cwd"] == kw["env"]["HOME"] != str(Path.home())
        assert kw["timeout"] == vision.WORKER_TIMEOUT_SECONDS
        assert kw["input"] == (b"\x01\x02" + len(a).to_bytes(4, "big") + a + len(b).to_bytes(4, "big") + b)
        kw["stdout"].write(json.dumps([vision._empty(1), vision._empty(1)]).encode())
        return Box(returncode=0)

    monkeypatch.setattr(vision.subprocess, "run", run)
    assert len(vision.analyze_local_vision_batch([a, b], estimate_pose=False)) == 2
    assert len(launches) == 1


def test_worker_timeout_is_a_hold_not_an_empty_success(monkeypatch, tmp_path):
    monkeypatch.setenv(vision.POSE_MODEL.environment, str(tmp_path / "pose.task"))

    def run(cmd, **_):
        raise subprocess.TimeoutExpired(cmd, vision.WORKER_TIMEOUT_SECONDS)

    monkeypatch.setattr(vision.subprocess, "run", run)
    result = vision.analyze_local_vision(_png(), detect_objects=False)
    assert result["poses"] == []
    assert result["engines"]["body_pose"]["status"] == "timeout"


@pytest.mark.skipif(sys.platform == "win32", reason="The worker needs POSIX resource limits (RLIMIT_*) and deliberately fails closed without them; Windows reports an error instead of unavailable.")
def test_bad_operator_model_refuses_inference_in_real_child(monkeypatch, tmp_path):
    fake = tmp_path / "object.tflite"
    fake.write_bytes(b"not the pinned artifact")
    monkeypatch.setenv(vision.OBJECT_MODEL.environment, str(fake))
    result = vision.analyze_local_vision(_png(), estimate_pose=False)
    assert result["objects"] == []
    engine = result["engines"]["object_detection"]
    assert engine["status"] == "unavailable" and engine["model_sha256"] is None
    assert str(fake) not in engine["reason"]


def test_geometry_output_clips_boxes_and_omits_face_or_out_of_frame_coordinates():
    valid = Box(
        categories=[Box(score=0.9, category_name="person")],
        bounding_box=Box(origin_x=-5, origin_y=10, width=25, height=80),
    )
    bad = Box(
        categories=[Box(score=0.9, category_name="person")],
        bounding_box=Box(origin_x=100, origin_y=10, width=25, height=80),
    )
    result, = vision._objects(Box(detections=[valid, bad]), 40, 30)
    assert result["bbox"] == {"x_min": 0, "y_min": 0.333333, "x_max": 0.5, "y_max": 1}
    good = Box(x=0.6, y=0.7, visibility=0.9, presence=0.8)
    outside = Box(x=-0.1, y=0.4, visibility=0.2, presence=0.5)
    row, = vision._poses(Box(pose_landmarks=[[good] * 11 + [outside] + [good] * 21]))
    assert [point["joint"] for point in row["landmarks"]] == list(vision.BODY_JOINTS)
    assert row["landmarks"][0] == {
        "joint": "left_shoulder", "x": None, "y": None, "in_frame": False, "visibility": 0.2, "presence": 0.5,
    }


def test_image_coordinates_are_exif_oriented_and_animated_frames_are_withheld():
    exif = Image.Exif()
    exif[274] = 6  # rotate 90 degrees clockwise when displaying
    output = io.BytesIO()
    Image.new("RGB", (40, 30)).save(output, format="JPEG", exif=exif)
    parsed, meta = vision._read_frame(output.getvalue())
    assert parsed.size == (30, 40)
    assert (meta["width"], meta["height"]) == (30, 40)

    anim = io.BytesIO()
    red, green = (Image.new("RGB", (20, 20), color) for color in ["red", "green"])
    red.save(anim, format="PNG", save_all=True, append_images=[green])
    assert vision._read_frame(anim.getvalue()) is None


def test_official_fixture_two_actual_local_models_with_malformed_frame_between():
    # Test-only provisioning is deliberate. No network client or vendored media.
    path = os.environ.get("PHAROS_VISION_TEST_IMAGE")
    if path is None or not all(os.environ.get(m.environment) for m in (vision.OBJECT_MODEL, vision.POSE_MODEL)):
        pytest.skip("Provision pinned models and official pose.jpg via local paths to exercise native inference.")
    fixture = Path(path).read_bytes()
    assert hashlib.sha256(fixture).hexdigest() == POSE_FIXTURE_SHA
    good, broken, last = vision.analyze_local_vision_batch([fixture, b"not an image", fixture])
    assert good == last
    assert {status["status"] for status in good["engines"].values()} == {"ok"}
    assert {status["status"] for status in broken["engines"].values()} == {"invalid_image"}
    assert broken["image"] is None and not broken["objects"] and not broken["poses"]
    assert (good["image"]["width"], good["image"]["height"]) == (1000, 667)
    subject = next(item for item in good["objects"] if item["label"] == "person")
    assert subject["score"] > 0.8
    assert subject["bbox"] == pytest.approx(
        {"x_min": 0.258, "y_min": 0.370315, "x_max": 0.763, "y_max": 0.958021}, abs=0.025,
    )
    pose = good["poses"][0]
    assert len(pose["landmarks"]) == 22
    shoulder = next(item for item in pose["landmarks"] if item["joint"] == "left_shoulder")
    assert shoulder["in_frame"] and shoulder["visibility"] > 0.9
    assert (shoulder["x"], shoulder["y"]) == pytest.approx((0.540816, 0.481987), abs=0.025)


def _pose(x, y=0.6):
    return {"landmarks": [
        {"joint": joint, "x": x + dx, "y": y + dy, "visibility": 0.9, "presence": 0.9, "in_frame": True}
        for joint, dx, dy in (
            ("left_shoulder", -0.03, 0), ("right_shoulder", 0.03, 0),
            ("left_hip", -0.025, 0.13), ("right_hip", 0.025, 0.13),
        )
    ]}


def test_combined_mode_withholds_pose_without_spatial_generic_person_support():
    def output(label, bbox):
        result = vision._empty(3, status="ok")
        result["image"] = {"width": 1000, "height": 667}
        result["objects"] = [{"label": label, "bbox": bbox}]
        result["poses"] = [_pose(0.7, 0.62)]
        return result

    local = {"x_min": 0.6, "y_min": 0.6, "x_max": 0.8, "y_max": 0.8}
    away = {"x_min": 0.0, "y_min": 0.0, "x_max": 0.2, "y_max": 0.2}
    for label, box in (("cat", local), ("person", away)):
        result = output(label, box)
        vision._corroborate_poses(result)
        assert result["withheld_poses"] == 1 and not result["poses"]
    supported = output("person", local)
    vision._corroborate_poses(supported)
    assert supported["withheld_poses"] == 0
    assert supported["poses"][0]["corroboration"] == "object_detector_person_box"
    only_pose = output("cat", local)
    only_pose["engines"]["object_detection"]["status"] = "not_requested"
    vision._corroborate_poses(only_pose)
    assert only_pose["poses"][0]["corroboration"] == "not_checked"


def test_official_nonhuman_fixture_has_generic_detections_without_body_overlay():
    path = os.environ.get("PHAROS_VISION_TEST_NONHUMAN_IMAGE")
    if path is None or not all(os.environ.get(m.environment) for m in (vision.OBJECT_MODEL, vision.POSE_MODEL)):
        pytest.skip("Provision the pinned native runtime/models and official cats_and_dogs.jpg to verify nonhuman inference.")
    data = Path(path).read_bytes()
    assert hashlib.sha256(data).hexdigest() == "a2eaa7ad3a1aae4e623dd362a5f737e8a88d122597ecd1a02b3e1444db56df9c"
    result = vision.analyze_local_vision(data)
    assert {status["status"] for status in result["engines"].values()} == {"ok"}
    assert {"cat"} <= {item["label"] for item in result["objects"]}
    assert not result["poses"]


def test_assignment_preserves_two_matches_independent_of_box_order_and_holds_ties():
    a = {"x_min": 0.18, "y_min": 0.4, "x_max": 0.55, "y_max": 0.9}
    b = {"x_min": 0.4, "y_min": 0.4, "x_max": 0.82, "y_max": 0.9}
    for boxes in ([b, a], [a, b]):
        result = vision._empty(3, status="ok")
        result["image"] = {"width": 1000, "height": 667}
        result["objects"] = [{"label": "person", "bbox": box} for box in boxes]
        result["poses"] = [_pose(0.46), _pose(0.67)]
        vision._corroborate_poses(result)
        assert result["withheld_poses"] == 0
        assert [boxes[item["object_box_index"]] for item in result["poses"]] == [a, b]
    result = vision._empty(3, status="ok")
    result["image"] = {"width": 1000, "height": 667}
    result["objects"] = [{"label": "person", "bbox": a}] * 2
    result["poses"] = [_pose(0.32)]
    vision._corroborate_poses(result)
    assert result["withheld_poses"] == 1 and result["poses"] == []


def test_weak_torso_is_not_published_even_when_detector_is_not_enabled():
    result = vision._empty(2, status="ok")
    result["image"] = {"width": 1000, "height": 667}
    collapsed = _pose(0.7)
    for joint in collapsed["landmarks"]:
        joint["x"] = 0.7 + (joint["x"] - 0.7) / 50
    result["poses"] = [collapsed]
    vision._corroborate_poses(result)
    assert result["withheld_poses"] == 1 and result["poses"] == []


def test_real_local_stress_keeps_valid_poses_but_holds_weak_boxes_and_torsos():
    path = os.environ.get("PHAROS_VISION_TEST_IMAGE")
    if path is None or not all(os.environ.get(m.environment) for m in (vision.OBJECT_MODEL, vision.POSE_MODEL)):
        pytest.skip("Provision pinned person image and local models for actual occlusion and scale stress.")
    raw = Path(path).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == POSE_FIXTURE_SHA
    source = Image.open(io.BytesIO(raw)).convert("RGB")

    def jpeg(image, **kwargs):
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=92, **kwargs)
        return out.getvalue()

    def doubled(separation):
        canvas = Image.new("RGB", source.size, (208, 208, 208))
        crop = source.crop((200, 180, 800, 650))
        crop.thumbnail((int(crop.width * 0.67), int(crop.height * 0.67)))
        for sign, subject in ((-1, crop), (1, ImageOps.mirror(crop))):
            canvas.paste(subject, (int((canvas.width - crop.width + sign * separation) / 2),
                                   (canvas.height - crop.height) // 2))
        return jpeg(canvas)

    occluded = source.copy()
    ImageDraw.Draw(occluded).rectangle((230, 210, 780, 368), fill=(231, 231, 231))
    distant = Image.new("RGB", source.size, (208, 208, 208))
    thumbnail = source.resize((150, 100))
    distant.paste(thumbnail, ((source.width - 150) // 2, (source.height - 100) // 2))
    exif = Image.Exif()
    exif[274] = 6
    original, hidden, small, two, overlap, rotated, corrupted, blank = vision.analyze_local_vision_batch([
        raw, jpeg(occluded), jpeg(distant), doubled(410), doubled(250),
        jpeg(source.transpose(Image.Transpose.ROTATE_90), exif=exif), raw[:256], _png(),
    ])
    assert len(original["poses"]) == 1
    assert len(hidden["objects"]) == 1 and hidden["objects"][0]["label"] == "person"
    assert not hidden["poses"] and hidden["withheld_poses"] >= 1
    assert not small["objects"] and small["withheld_objects"] >= 1 and not small["poses"]
    assert len(two["poses"]) == 2
    assert len({pose["object_box_index"] for pose in two["poses"]}) == 2
    assert len(overlap["poses"]) == 1 and overlap["withheld_poses"] >= 1
    assert rotated["image"] == original["image"] and len(rotated["poses"]) == 1
    for name in ("left_shoulder", "right_hip"):
        first = next(j for j in original["poses"][0]["landmarks"] if j["joint"] == name)
        turn = next(j for j in rotated["poses"][0]["landmarks"] if j["joint"] == name)
        assert (first["x"], first["y"]) == pytest.approx((turn["x"], turn["y"]), abs=0.03)
    assert corrupted["engines"]["body_pose"]["status"] == "invalid_image"
    assert corrupted["image"] is None and not corrupted["objects"] and not corrupted["poses"]
    assert {state["status"] for state in blank["engines"].values()} == {"ok"}
    assert not blank["objects"] and not blank["poses"]
