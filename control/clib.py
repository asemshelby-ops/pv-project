"""firmware/libraries/PvDaq/src/pv_ctrl_logic.c compiled with gcc into a shared library and
bound with ctypes: the SAME code the ESP32 runs decides here too (tests/test_ctrl_logic.py,
control/sim.py). PROPOSAL pending the supervisor."""
import ctypes
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "firmware/libraries/PvDaq/src"
C_FILES = ["pv_ctrl_logic.c"]

u8, u32, i32, f32 = ctypes.c_uint8, ctypes.c_uint32, ctypes.c_int32, ctypes.c_float
_LIB = None


def find_gcc():
    return shutil.which("gcc")


def lib():
    """The logic as a shared library (once per process), warnings as errors."""
    global _LIB
    if _LIB is not None:
        return _LIB
    out = pathlib.Path(tempfile.mkdtemp(prefix="pvctrl_")) / "pv_ctrl_logic.so"
    subprocess.run([find_gcc(), "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-shared",
                    "-fPIC", *[str(SRC / f) for f in C_FILES], "-o", str(out), "-lm"],
                   check=True)
    so = ctypes.CDLL(str(out))
    so.ctrl_mode_text.argtypes = [ctypes.c_int]
    so.ctrl_mode_text.restype = ctypes.c_char_p
    so.ctrl_mode_parse.argtypes = [ctypes.c_char_p]
    so.ctrl_mode_refusal.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    so.ctrl_mode_refusal.restype = ctypes.c_char_p
    so.ctrl_boot_mode.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    so.ctrl_manual_pump_allowed.argtypes = [ctypes.c_int]
    _LIB = so
    return so
