"""Exercise opt-in duplicate detection against synthesized evaluation inputs."""

import json
from pathlib import Path
import subprocess
import sys

from eval.holdout_manifest import seal, verify


CLI = Path(__file__).resolve().parents[1] / "eval/holdout_manifest.py"


def _corpora(tmp_path):
    held = tmp_path / "held"
    reused = tmp_path / "reused"
    held.mkdir()
    reused.mkdir()
    return held, reused


def test_text_normalization_adds_nfc_bom_whitespace_matches_without_repeating_exact(tmp_path):
    held, reused = _corpora(tmp_path)
    (held / "quote.txt").write_bytes("Café   feeder\n day 30".encode())
    (reused / "archive.md").write_bytes("Cafe\u0301 feeder\r\n\tday 30".encode("utf-16"))
    (reused / "second-source.text").write_bytes("Café feeder\tday 30".encode("utf-32"))
    (reused / "exact.txt").write_bytes((held / "quote.txt").read_bytes())
    normal = seal(held, [reused], normalized=True)
    assert normal["exact_byte_overlap"] == ["quote.txt"]
    assert normal["normalized_overlap"]["hits"] == [
        {"path": "quote.txt", "mode": "normalized_text", "known_matches": 2,
         "example_known_corpus_1_based": 1, "example_known_path": "archive.md"}
    ]
    assert "normalized_overlap" not in seal(held, [reused])


def test_json_canonicalizes_encodings_order_and_exact_equivalent_decimals(tmp_path):
    held, reused = _corpora(tmp_path)
    exact_key_order = '{"rating": 5.00e+1, "list":[1, true], "word":"Café"}'
    variant = '{"word":"Caf\\u00e9","list":[1.0,true],"rating":50}'
    (held / "new.json").write_text(exact_key_order, encoding="utf-8")
    (reused / "source.json").write_bytes(variant.encode("utf-16"))
    # Preserve array order, Boolean versus number, and changes beyond IEEE754 precision.
    (held / "ordered.json").write_text('{"list":[1,2]}')
    (reused / "different-order.json").write_text('{"list":[2,1]}')
    (held / "bool.json").write_text('{"yes": true}')
    (reused / "number.json").write_text('{"yes": 1}')
    (held / "precise.json").write_text('{"n": 10000000000000000000000000000000.00001}')
    (reused / "precise-change.json").write_text('{"n": 10000000000000000000000000000000.00002}')
    out = seal(held, [reused], normalized=True)
    assert out["exact_byte_overlap"] == []
    assert [(row["path"], row["mode"]) for row in out["normalized_overlap"]["hits"]] == [
        ("new.json", "canonical_json"),
    ]


def test_skipped_content_visible_and_not_equated_with_valid_structures(tmp_path):
    held, reused = _corpora(tmp_path)
    (held / "duplicated-key.json").write_text('{"n":1,"n":2}')
    (held / "nan.json").write_text('{"n":NaN}')
    (held / "unknown.pdf").write_bytes(b"test-only data")
    (reused / "valid.json").write_text('{"n":2}')
    (reused / "binary.txt").write_bytes(b"\xff\xff")
    summary = seal(held, [reused], normalized=True)["normalized_overlap"]
    assert summary["hits"] == []
    assert summary["skipped_by_reason"] == {
        "holdout": {"invalid_or_unsupported_json": 2, "unsupported_file_type": 1},
        "known_corpora": {"invalid_or_unsupported_encoding": 1},
    }


def test_real_cli_keeps_format_one_and_rejects_reencoded_overlap_when_asked(tmp_path):
    held, reused = _corpora(tmp_path)
    (held / "quote.txt").write_bytes(b"Supplier\r\n provision 3")
    (reused / "old.txt").write_bytes(b"Supplier provision 3")
    plain = tmp_path / "original-seal.json"
    strict = tmp_path / "normalized-seal.json"
    prefix = [sys.executable, str(CLI)]
    tail = ["--known-corpus", str(reused)]
    legacy = subprocess.run([*prefix, "seal", str(held), str(plain), *tail],
                            capture_output=True, text=True, check=False)
    assert legacy.returncode == 0 and json.loads(plain.read_text())["format"] == 1
    rejected = subprocess.run([*prefix, "seal", str(held), str(strict), *tail, "--normalized-overlap"],
                              capture_output=True, text=True, check=False)
    assert rejected.returncode == 1 and not strict.exists()
    assert json.loads(rejected.stdout)["normalized_overlap"]["hits"][0]["path"] == "quote.txt"
    recheck = subprocess.run([*prefix, "verify", str(held), str(plain), *tail, "--normalized-overlap"],
                             capture_output=True, text=True, check=False)
    assert recheck.returncode == 1 and json.loads(recheck.stdout)["changed"] == []


def test_verify_reuses_normalized_profile_and_byte_identity(tmp_path):
    held, reused = _corpora(tmp_path)
    (held / "fixture.json").write_text('{"b": 2, "a": 1.0}')
    (reused / "variant.json").write_text('{"b": 3, "a": 1}')
    saved = seal(held, [reused], normalized=True)
    assert saved["normalized_overlap"]["hits"] == []
    (reused / "variant.json").write_text('{"a":1,"b":2}')
    result = verify(held, saved, [reused])
    assert result["changed"] == [] and result["normalized_overlap"]["hits"]
    (held / "fixture.json").write_text('{"a":1,"b":2}')
    assert verify(held, saved, [reused])["changed"] == ["fixture.json"]
