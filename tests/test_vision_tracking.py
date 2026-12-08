from __future__ import annotations

import pytest
from pydantic import ValidationError

from pharos.vision_tracking import TrackingDetection, TrackingFrame, track_clip_detections


def detection(x, category="person", *, y=.30, span=.10, height=None):
    return TrackingDetection(category=category, bbox=(x, y, x + span, y + (height or span)), confidence=.80)


def frame(now, *items):
    return TrackingFrame(timestamp_seconds=now, detections=list(items))


def tags(frame_result):
    return [(d.track_id, d.association) for d in frame_result.detections]


def test_moving_forklift_and_person_have_deterministic_distinct_tracks_per_clip():
    inputs = [
        frame(.0, detection(.10, "forklift"), detection(.70)),
        frame(.5, detection(.67), detection(.14, "forklift")),
        frame(1.0, detection(.18, "forklift"), detection(.64)),
    ]
    first = track_clip_detections(inputs)
    assert first.track_count == 2
    fork, person = [d.track_id for d in first.frames[0].detections]
    assert fork != person and fork and person
    assert tags(first.frames[1]) == [(person, "continued"), (fork, "continued")]
    assert tags(first.frames[2]) == [(fork, "continued"), (person, "continued")]
    assert track_clip_detections(inputs) == first
    other = track_clip_detections([frame(.0, detection(.80, "forklift"))])
    assert other.frames[0].detections[0].track_id == "track-0001"
    assert first.policy == "anonymous_clip_local_geometry_v1"
    assert any("not person or object identity" in item for item in first.limitations)
    assert set(first.frames[0].detections[0].model_dump()) == {"category", "bbox", "confidence", "track_id", "association"}


def test_ambiguous_person_overlap_abstains_and_reappearing_objects_get_fresh_ids():
    inputs = [
        frame(.0, detection(.25), detection(.55)),
        frame(.4, detection(.30), detection(.50)),
        frame(.8, detection(.39), detection(.41)),
        frame(1.2, detection(.30), detection(.50)),
    ]
    tracks = track_clip_detections(inputs)
    before = {d.track_id for d in tracks.frames[1].detections}
    assert len(before) == 2 and None not in before
    assert tags(tracks.frames[2]) == [(None, "ambiguous"), (None, "ambiguous")]
    assert all(d.track_id not in before and d.association == "new_track" for d in tracks.frames[3].detections)


def test_visible_motion_crossing_breaks_tracks_even_with_nonoverlapping_current_boxes():
    inputs = [
        frame(.0, detection(.145, span=.12, height=.42), detection(.715, span=.12, height=.42)),
        frame(.5, detection(.31, span=.12, height=.42), detection(.55, span=.12, height=.42)),
        frame(1.0, detection(.49, span=.12, height=.42), detection(.36, span=.12, height=.42)),
        frame(1.5, detection(.62, span=.12, height=.42), detection(.25, span=.12, height=.42)),
    ]
    out = track_clip_detections(inputs)
    initial_ids = {d.track_id for d in out.frames[0].detections}
    assert all(d.association == "continued" for d in out.frames[1].detections)
    assert all(d.track_id not in initial_ids for d in out.frames[-1].detections)
    assert inputs[2].detections[1].bbox[2] < inputs[2].detections[0].bbox[0]
    assert tags(out.frames[2]) == [(None, "ambiguous"), (None, "ambiguous")]


@pytest.mark.parametrize(("items", "last_tag"), [
    ([frame(0, detection(.25)), frame(.5), frame(1, detection(.26))], "continued"),
    ([frame(0, detection(.25)), frame(.5), frame(1), frame(1.5, detection(.26))], "new_track"),
    ([frame(0, detection(.25)), frame(2.1, detection(.26))], "new_track"),
])
def test_small_gaps_may_continue_but_long_frame_or_time_gaps_do_not(items, last_tag):
    out = track_clip_detections(items)
    first_id = out.frames[0].detections[0].track_id
    last = out.frames[-1].detections[0]
    assert last.association == last_tag
    assert (last.track_id == first_id) == (last_tag == "continued")


def test_missing_duplicate_and_backward_timestamps_do_not_bridge_ids():
    out = track_clip_detections([
        frame(0, detection(.25)), frame(None, detection(.26)), frame(1, detection(.27)),
        frame(1, detection(.27)), frame(.8, detection(.28)), frame(1.5, detection(.29)),
    ])
    assert [f.frame_index for f in out.frames] == list(range(6))
    assert [tags(out.frames[i]) for i in (1, 3, 4)] == [[(None, "timestamp_unavailable")]] * 3
    assert [tags(out.frames[i])[0][1] for i in (0, 2, 5)] == ["new_track"] * 3
    assert len({tags(out.frames[i])[0][0] for i in (0, 2, 5)}) == 3


def test_duplicate_frame_detections_and_invalid_boxes_fail_safe():
    overlap = track_clip_detections([frame(0, detection(.25), detection(.25))])
    assert tags(overlap.frames[0]) == [(None, "ambiguous"), (None, "ambiguous")]
    assert overlap.track_count == 0
    with pytest.raises(ValidationError):
        TrackingDetection(category="person", bbox=(.5, .3, .4, .6))
    with pytest.raises(ValidationError):
        TrackingFrame(timestamp_seconds=float("nan"), detections=[])
    with pytest.raises(ValueError):
        track_clip_detections([], max_gap_seconds=11)



def test_single_merged_detection_cannot_choose_a_person_from_equal_candidates():
    out = track_clip_detections([
        frame(0, detection(.24, span=.16), detection(.44, span=.16)),
        frame(.5, detection(.34, span=.16)),
        frame(1, detection(.25, span=.16), detection(.45, span=.16)),
    ])
    assert tags(out.frames[1]) == [(None, "ambiguous")]
    assert all(d.association == "new_track" for d in out.frames[2].detections)


# These stress boxes are measured from independent raster masks, rather than
# being copied from the tracker's projection or its overlap calculations.
_RENDER_DIM = (200, 160)


def _raster_frames(sequence, *, reverse=False):
    from PIL import Image, ImageDraw

    w, h = _RENDER_DIM
    result = []
    names = []
    for i, (timestamp, drawings) in enumerate(sequence):
        if reverse and i % 2:
            drawings = list(reversed(drawings))
        detections = []
        names.append([name for name, _, _ in drawings])
        for _, category, rectangle in drawings:
            x, y, cw, ch = rectangle
            mask = Image.new("1", _RENDER_DIM)
            ImageDraw.Draw(mask).rectangle((x, y, x + cw - 1, y + ch - 1), fill=1)
            left, top, right, bottom = mask.getbbox()
            detections.append(TrackingDetection(category=category, bbox=(left / w, top / h, right / w, bottom / h)))
        result.append(TrackingFrame(timestamp_seconds=timestamp, detections=detections))
    return result, names


def _run_raster(sequence, *, reverse=False, **kwargs):
    frames, names = _raster_frames(sequence, reverse=reverse)
    tracked = track_clip_detections(frames, **kwargs)
    return [{name: hit for name, hit in zip(keys, frame_out.detections, strict=True)}
            for keys, frame_out in zip(names, tracked.frames, strict=True)]


def test_raster_variable_cadence_preserves_clear_motion():
    clip = [
        (0.0, [("lift", "forklift", (20, 52, 20, 26))]),
        (0.1, [("lift", "forklift", (24, 52, 20, 26))]),
        (1.0, [("lift", "forklift", (60, 52, 20, 26))]),
    ]
    out = _run_raster(clip)
    assert {row["lift"].track_id for row in out} == {"track-0001"}
    assert out[-1]["lift"].association == "continued"


def test_raster_sparse_crossing_does_not_swap_people_with_apparent_nearest_boxes():
    clip = [
        (0.0, [("left", "person", (40, 46, 20, 44)), ("right", "person", (124, 46, 20, 44))]),
        (0.1, [("left", "person", (44, 46, 20, 44)), ("right", "person", (120, 46, 20, 44))]),
        (2.0, [("left", "person", (114, 46, 20, 44)), ("right", "person", (50, 46, 20, 44))]),
        (2.2, [("left", "person", (122, 46, 20, 44)), ("right", "person", (42, 46, 20, 44))]),
    ]
    out = _run_raster(clip)
    original = {row.track_id for row in out[0].values()}
    assert {row.association for row in out[1].values()} == {"continued"}
    assert {row.association for row in out[2].values()} == {"ambiguous"}
    assert {row.track_id for row in out[2].values()} == {None}
    assert not any(row.track_id in original for row in out[-1].values())


def test_raster_boundary_exit_allows_new_entry_but_in_frame_occlusion_may_continue():
    clip = [
        (.0, [("exit", "person", (0, 34, 17, 38)), ("lift", "forklift", (84, 84, 29, 31))]),
        (.4, [("exit", "person", (0, 34, 16, 38)), ("lift", "forklift", (87, 84, 29, 31))]),
        (.8, []),
        (1.1, [("entry", "person", (0, 34, 16, 38)), ("lift", "forklift", (95, 84, 29, 31))]),
    ]
    out = _run_raster(clip, reverse=True)
    assert out[1]["exit"].association == "continued"
    assert out[3]["entry"].association == "new_track"
    assert out[3]["entry"].track_id != out[0]["exit"].track_id
    assert out[3]["lift"].track_id == out[0]["lift"].track_id and out[3]["lift"].association == "continued"


def test_raster_parallel_similar_boxes_and_independent_forklift_are_order_invariant():
    clip = [(i * .19, [
        ("left", "person", (34 + i * 4, 43, 18, 38)),
        ("right", "person", (60 + i * 4, 43, 18, 38)),
        ("fork", "forklift", (35 + i * 6, 46, 29, 26)),
    ]) for i in range(8)]
    forward, reverse = _run_raster(clip), _run_raster(clip, reverse=True)
    assert forward == reverse
    distinct = {row.track_id for row in forward[0].values()}
    assert len(distinct) == 3 and None not in distinct
    for first_name in forward[0]:
        assert [row[first_name].association for row in forward] == ["new_track"] + ["continued"] * 7
        assert {row[first_name].track_id for row in forward} == {forward[0][first_name].track_id}


def test_raster_accelerating_compact_equipment_can_continue_across_irregular_samples():
    # Short boxes lose all overlap on the final sparse interval. The first
    # three observations support a straight acceleration hypothesis.
    clip = [
        (0.0, [("fork", "forklift", (35, 52, 12, 12))]),
        (.12, [("fork", "forklift", (40, 52, 12, 12))]),
        (.24, [("fork", "forklift", (49, 52, 12, 12))]),
        (.52, [("fork", "forklift", (88, 52, 12, 12))]),
    ]
    out = _run_raster(clip)
    assert [row["fork"].association for row in out] == ["new_track", "continued", "continued", "continued"]
    assert len({row["fork"].track_id for row in out}) == 1


def test_moving_track_does_not_attach_to_replacement_while_measurement_drops():
    clip = [
        (0.0, [("first", "person", (32, 48, 20, 30))]),
        (.2, [("first", "person", (42, 48, 20, 30))]),
        (.4, []),
        (.6, [("replacement", "person", (42, 48, 20, 30))]),
    ]
    out = _run_raster(clip)
    assert out[1]["first"].association == "continued"
    assert out[-1]["replacement"].association == "new_track"
    assert out[-1]["replacement"].track_id != out[0]["first"].track_id


def test_moving_track_can_continue_when_capture_returns_in_expected_direction():
    clip = [
        (0.0, [("first", "person", (32, 48, 20, 30))]),
        (.2, [("first", "person", (42, 48, 20, 30))]),
        (.4, []),
        (.6, [("first", "person", (63, 48, 20, 30))]),
    ]
    out = _run_raster(clip)
    assert out[-1]["first"].association == "continued"
    assert out[-1]["first"].track_id == out[0]["first"].track_id
