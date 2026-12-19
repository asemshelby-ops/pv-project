"""Structural checks for ENABLE_TINYML shadow mode in firmware/logger (default OFF = 0).

Verifies:
- ENABLE_TINYML defaults to 0 in pv_config.h (same #ifndef pattern as ENABLE_PUMP);
- All TinyML includes, globals, setup, and shadow inference in logger.ino sit inside
  #if ENABLE_TINYML guards;
- Shadow mode reuses firmware/tinyml_nasim/nasim_mlp_tflm.h (shared with tinyml_nasim.ino),
  feeds the same det.f[] features already computed for NASIM-GBT, and only prints to Serial
  without touching alarm, row fields, CSV columns, or pump/control logic;
- Default logger sketch profile (esp32) stays untouched without Chirale_TensorFLowLite,
  while logger_tinyml builds with -DENABLE_TINYML=1 and PartitionScheme=min_spiffs.
"""
import importlib.util
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = (ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text(encoding="utf-8").replace("\r\n", "\n")
LOGGER = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")
TINYML_INO = (ROOT / "firmware/tinyml_nasim/tinyml_nasim.ino").read_text(encoding="utf-8").replace("\r\n", "\n")
TFLM_HDR = (ROOT / "firmware/tinyml_nasim/nasim_mlp_tflm.h").read_text(encoding="utf-8").replace("\r\n", "\n")
MODEL_HDR = (ROOT / "firmware/tinyml_nasim/nasim_mlp_model.h").read_text(encoding="utf-8").replace("\r\n", "\n")
LOGGER_YAML = (ROOT / "firmware/logger/sketch.yaml").read_text(encoding="utf-8").replace("\r\n", "\n")


def _extract_tinyml_blocks(src: str) -> list[str]:
    return re.findall(r"#if ENABLE_TINYML\n(.*?)#endif", src, flags=re.S)


def _strip_tinyml_blocks(src: str) -> str:
    return re.sub(r"#if ENABLE_TINYML\n.*?#endif", "", src, flags=re.S)


def test_enable_tinyml_defaults_to_zero_like_enable_pump():
    assert "#ifndef ENABLE_TINYML\n#define ENABLE_TINYML 0" in CONFIG


def test_fixed_2808_byte_per_tensor_model_is_reused_by_both_sketches():
    assert "/* 2808 bytes */" in MODEL_HDR
    assert '#include "nasim_mlp_model.h"' in TFLM_HDR
    assert '#include "nasim_mlp_tflm.h"' in TINYML_INO
    assert '#include "nasim_mlp_tflm.h"' in LOGGER


def test_nothing_tinyml_leaks_outside_if_enable_tinyml_guards_in_logger():
    stripped = _strip_tinyml_blocks(LOGGER)
    for forbidden in ("nasim_mlp", "mlp_raw", "mlp_ok", "mlp_run", "mlp_quiet", "setup_tflm",
                      "kArenaSize", "g_arena", "Chirale_TensorFlowLite", "tensorflow/lite"):
        assert forbidden not in stripped, f"{forbidden} found outside #if ENABLE_TINYML"


def test_shadow_mode_reuses_det_f_and_never_alters_alarm_or_row_or_pump():
    blocks = _extract_tinyml_blocks(LOGGER)
    assert len(blocks) >= 5
    combined = "\n".join(blocks)
    # Feeds the exact same 10 features computed by gbt_update(&det, &s)
    assert "det.f[k]" in combined
    assert "mlp_raw(" in combined
    # Serial debug only (with '#' status prefix and SYNTHETIC label)
    assert "# tinyml shadow (SYNTHETIC)" in combined
    # Never mutates NASIM-GBT alarm, CSV row fields, SD/store, or pump/control state
    for forbidden in ("alarm |=", "alarm =", "row.", "ctrlAlarm", "pump.", "pvstore_", "pvlog_"):
        assert forbidden not in combined, f"shadow block must not touch {forbidden}"


def test_default_logger_profile_has_no_tflm_and_build_all_has_logger_tinyml():
    esp32_block = LOGGER_YAML.split("  esp32:\n")[1].split("  esp32_tinyml:\n")[0]
    tinyml_block = LOGGER_YAML.split("  esp32_tinyml:\n")[1]
    assert "Chirale_TensorFLowLite" not in esp32_block
    assert "PartitionScheme=min_spiffs" not in esp32_block
    assert "Chirale_TensorFLowLite (2.0.0)" in tinyml_block
    assert "PartitionScheme=min_spiffs" in tinyml_block
    assert "default_profile: esp32" in LOGGER_YAML

    spec = importlib.util.spec_from_file_location("build_all", ROOT / "firmware/build_all.py")
    ba = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ba)
    tinyml_entries = [b for b in ba.BUILDS if b[1] == "logger_tinyml"]
    assert len(tinyml_entries) == 1
    assert "-DENABLE_TINYML=1" in tinyml_entries[0][2]
