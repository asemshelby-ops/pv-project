"""Compile every Phase 0 sketch with its pinned profile (sketch.yaml) and all warnings on.

    python firmware/build_all.py            (all sketches)
    python firmware/build_all.py logger     (names containing "logger")

Compile only: nothing is flashed. The logger also compiles export/c (NASIM), so it
gets the include paths to export/c and export/c/generated as extra compiler flags.
The logger is compiled twice: as it is flashed today (ENABLE_PUMP 0, HAS_FLOW 0 in
pv_config.h), with the pump and the flow sensor switched on ("logger_pump"), and as the
bucket-test build ("logger_bucket", -DBUCKET_TEST=1: pump and flow on, PUMP_D_MIN 0.15,
PUMP_I_DRY_A 0.05; BRINGUP section 14), so the pump code is always build-checked. (The PWM load and its builds were removed on 2026-11-21.)
Prints, per sketch, OK / FAILED, the flash and RAM use, and every warning that
comes from this project's own files (warnings inside the pinned third-party
libraries, which live under Arduino15 or ~/.arduino15 on Linux, are only counted).
"""
import pathlib
import re
import subprocess
import sys

FW = pathlib.Path(__file__).resolve().parent
ROOT = FW.parent
SKETCHES = (sorted(p.parent for p in FW.glob("tests/*/sketch.yaml"))
            + [FW / "hello_nasim", FW / "nasim_replay", FW / "logger", FW / "tinyml_nasim"])
BUILDS = [(s, s.name, "") for s in SKETCHES] + [
    (FW / "logger", "logger_pump", " -DENABLE_PUMP=1 -DHAS_FLOW=1"),
    (FW / "logger", "logger_tinyml", " -DENABLE_TINYML=1"),
    (FW / "logger", "logger_pump_float",
     " -DENABLE_PUMP=1 -DHAS_FLOW=1 -DHAS_FLOAT=1 -DENABLE_WASHOUT=1 -DENABLE_BLOCKS=1"),
    (FW / "logger", "logger_wifi",
     " -DENABLE_PUMP=1 -DHAS_FLOW=1 -DHAS_FLOAT=1 -DHAS_WIFI=1"),
    (FW / "logger", "logger_bucket", " -DBUCKET_TEST=1")]


def compile_sketch(sketch, name, define):
    cmd = ["arduino-cli", "compile", "--warnings", "all", "--build-path",
           str(ROOT / "out/firmware_build" / name)]
    if "ENABLE_TINYML=1" in define:
        # Shadow-mode TFLite Micro build uses the esp32_tinyml profile (adds
        # Chirale_TensorFLowLite 2.0.0 + PartitionScheme=min_spiffs) without altering esp32.
        cmd += ["--profile", "esp32_tinyml"]
    elif "HAS_WIFI=1" in define:
        # Wi-Fi + TLS + WebServer + ArduinoOTA (~1.39 MB) exceeds the default 1.25 MB OTA slot;
        # min_spiffs provides dual 1.9 MB OTA slots (full rollback) + 128 KB LittleFS.
        cmd += ["--fqbn", "esp32:esp32:esp32wrover:PartitionScheme=min_spiffs"]
    cmd.append(str(sketch))
    if sketch.name in ("logger", "nasim_replay", "tinyml_nasim"):
        inc = f"-I{ROOT / 'export/c'} -I{ROOT / 'export/c/generated'}".replace("\\", "/")
        if "ENABLE_TINYML=1" in define:
            inc += f" -I{FW / 'tinyml_nasim'}".replace("\\", "/")
        inc += define
        cmd += ["--build-property", f"compiler.c.extra_flags={inc}",
                "--build-property", f"compiler.cpp.extra_flags={inc}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = r.stdout + r.stderr
    warnings = [l for l in out.splitlines() if "warning:" in l]
    own = [l for l in warnings if "arduino15" not in l.lower()]   # third-party: Arduino15 (Windows) or .arduino15 (Linux)
    flash = re.search(r"Sketch uses (\d+) bytes \((\d+)%\)", out)
    ram = re.search(r"Global variables use (\d+) bytes \((\d+)%\)", out)
    return r.returncode == 0, out, own, len(warnings) - len(own), flash, ram


def main():
    pick = sys.argv[1] if len(sys.argv) > 1 else ""
    failed = 0
    for s, name, define in BUILDS:
        if pick not in name:
            continue
        ok, out, own, lib_warn, flash, ram = compile_sketch(s, name, define)
        rel = s.relative_to(FW).as_posix() + (f"  [{define.strip()}]" if define else "")
        if not ok:
            failed += 1
            errors = [l for l in out.splitlines() if "error" in l.lower()]
            print(f"FAILED  {rel}\n" + "\n".join("        " + l for l in errors or out.splitlines()))
            continue
        print(f"OK      {rel:30s} flash {flash[1]:>7} B ({flash[2]}%)  RAM {ram[1]:>6} B ({ram[2]}%)"
              f"  own warnings {len(own)}  library warnings {lib_warn}")
        for w in own:
            print("        " + w)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
