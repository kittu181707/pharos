from eval.holdout_manifest import seal, verify


def test_seal_detects_duplicate_bytes_even_with_different_names(tmp_path):
    held, reused = tmp_path / "holdout", tmp_path / "used"
    held.mkdir()
    reused.mkdir()
    (held / "new.pdf").write_bytes(b"synthetic common artifact")
    (reused / "source.pdf").write_bytes(b"synthetic common artifact")
    result = seal(held, [reused])
    assert result["exact_byte_overlap"] == ["new.pdf"]


def test_verifier_reports_changed_files_without_relabeling(tmp_path):
    (tmp_path / "case").write_text("synthetic study condition")
    (tmp_path / "labels").write_text("synthetic expert label")
    sealed = seal(tmp_path, [])
    (tmp_path / "case").write_text("updated fixture")
    (tmp_path / "labels").unlink()
    (tmp_path / "extra").write_text("new")
    result = verify(tmp_path, sealed, [])
    assert result["changed"] == ["case"]
    assert result["missing"] == ["labels"] and result["additional"] == ["extra"]
