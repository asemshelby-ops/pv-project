"""Tests verifying the frozen nasim-v1.0 artifact bundle, SHA-256 manifest, and §11 preregistration."""
import hashlib
import pathlib

import lightgbm as lgb

FREEZE_DIR = pathlib.Path("models/nasim_v1.0")
MANIFEST = FREEZE_DIR / "SHA256SUMS.txt"
PREREG = pathlib.Path("docs/PREREGISTRATION.md")


def test_nasim_v1_freeze_sha256_manifest_and_preregistration_match():
    assert MANIFEST.exists(), "models/nasim_v1.0/SHA256SUMS.txt missing"
    prereg_text = PREREG.read_text(encoding="utf-8")
    assert "## 11. Prospective Makkah Field Evaluation (`nasim-v1.0` Freeze)" in prereg_text

    lines = [ln.strip() for ln in MANIFEST.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 11

    seen_files = set()
    for ln in lines:
        expected_hash, rel = ln.split("  ", 1)
        p = FREEZE_DIR / rel
        assert p.exists(), f"missing frozen artifact: {p}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in frozen artifact {p} (must be LF)"
        actual_hash = hashlib.sha256(raw).hexdigest()
        assert actual_hash == expected_hash, f"SHA-256 mismatch for {rel}: {actual_hash} != {expected_hash}"
        assert expected_hash in prereg_text, f"SHA-256 for {rel} missing from docs/PREREGISTRATION.md §11"
        seen_files.add(rel)

    # Confirm Time-GBT is strictly excluded from the frozen v1.0 deployment bundle
    all_files = {p.relative_to(FREEZE_DIR).as_posix() for p in FREEZE_DIR.rglob("*") if p.is_file()}
    assert not any("time" in f.lower() for f in all_files), f"Time-GBT leaked into freeze: {all_files}"
    assert seen_files | {"SHA256SUMS.txt"} == all_files


def test_nasim_v1_frozen_lightgbm_models_load_with_exact_tree_counts():
    expected = {
        "nasim_gbt_real_sandia.txt": 50,
        "cause_gbt_sandia.txt": 75,
        "size_gbt_sandia.txt": 30,
    }
    for fname, n_trees in expected.items():
        b = lgb.Booster(model_file=str(FREEZE_DIR / fname))
        assert b.num_trees() == n_trees, (fname, b.num_trees(), n_trees)
