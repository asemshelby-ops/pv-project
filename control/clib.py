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
MAX_ARMS = 8


class Saved(ctypes.Structure):          # mirrors ctrl_saved_t (pv_ctrl_logic.h), same order
    _fields_ = [("magic", u32), ("seed", u32), ("block", u32), ("pos", u32),
                ("next_event_id", u32), ("open_event", u32), ("n_arms", u8),
                ("arm_pct", u8 * MAX_ARMS), ("pad", u8 * 3)]


class Cfg(ctypes.Structure):            # mirrors ctrl_cfg_t
    _fields_ = [("spray_ms", u32), ("d_min", f32)]


class Event(ctypes.Structure):          # mirrors ctrl_event_t
    _fields_ = [("id", u32), ("arm", i32), ("pct", u32), ("block", u32), ("pos", u32),
                ("seed", u32), ("start_ms", u32), ("score", f32), ("sprayed_ms", u32),
                ("end", u32), ("skip", u32)]


class Ctrl(ctypes.Structure):           # mirrors ctrl_t
    _fields_ = [("cfg", Cfg), ("s", Saved), ("dirty", u32), ("interrupted", u32),
                ("active", u32), ("duty", f32), ("last_ms", u32), ("ev", Event)]


OFF, MANUAL, AUTO = 0, 1, 2
IGNORED, STARTED, SKIPPED = 0, 1, 2
END = {0: "", 1: "done", 2: "mode change", 3: "operator stop", 4: "reboot"}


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
    P, E = ctypes.POINTER(Ctrl), ctypes.POINTER(Event)
    so.ctrl_init.argtypes = [P, ctypes.POINTER(Cfg)]
    so.ctrl_set_arms.argtypes = [P, ctypes.POINTER(u8), ctypes.c_int, u32]
    so.ctrl_arms_error_text.argtypes = [ctypes.c_int]
    so.ctrl_load.argtypes = [P, ctypes.c_void_p, u32]
    so.ctrl_auto_refusal.argtypes = [P]
    so.ctrl_block_order.argtypes = [u32, u32, ctypes.c_int, ctypes.POINTER(u8)]
    so.ctrl_next_arm.argtypes = [P]
    so.ctrl_alarm.argtypes = [P, ctypes.c_int, u32, f32, E]
    so.ctrl_service.argtypes = [P, u32, ctypes.c_int, E]
    so.ctrl_abort.argtypes = [P, u32, u32, E]
    for f in (so.ctrl_arms_error_text, so.ctrl_auto_refusal, so.ctrl_end_text, so.ctrl_skip_text):
        f.restype = ctypes.c_char_p
    so.ctrl_end_text.argtypes = so.ctrl_skip_text.argtypes = [u32]
    for f in (so.ctrl_sizeof, so.ctrl_saved_sizeof, so.ctrl_event_sizeof):
        f.restype = u32
    assert so.ctrl_sizeof() == ctypes.sizeof(Ctrl)            # the mirrors above are in step
    assert so.ctrl_saved_sizeof() == ctypes.sizeof(Saved)
    assert so.ctrl_event_sizeof() == ctypes.sizeof(Event)
    _LIB = so
    return so


class Controller:
    """One ctrl_t, as the logger holds it. `saved` is the NVS blob (bytes) after the last
    save: the logger writes it whenever the logic sets `dirty`."""

    def __init__(self, arms=(0, 30, 50, 70, 100), seed=1, spray_s=60.0, d_min=0.30, so=None):
        self.so = so or lib()
        self.cfg = Cfg(spray_ms=int(round(spray_s * 1000)), d_min=d_min)
        self.C = Ctrl()
        self.so.ctrl_init(ctypes.byref(self.C), ctypes.byref(self.cfg))
        if arms is not None:
            err = self.set_arms(arms, seed)
            assert err == 0, self.so.ctrl_arms_error_text(err)
        self.saved = None
        self.save()

    def set_arms(self, arms, seed):
        a = (u8 * len(arms))(*arms)
        return self.so.ctrl_set_arms(ctypes.byref(self.C), a, len(arms), seed)

    def save(self):
        """What the logger does when dirty is set: the blob goes to NVS."""
        if self.C.dirty:
            self.saved = bytes(self.C.s)
            self.C.dirty = 0

    @classmethod
    def reboot(cls, blob, spray_s=60.0, d_min=0.30, so=None):
        """A board restart: a fresh ctrl_t and the blob read back from NVS."""
        c = cls(arms=None, spray_s=spray_s, d_min=d_min, so=so)
        buf = ctypes.create_string_buffer(blob, len(blob))
        assert c.so.ctrl_load(ctypes.byref(c.C), buf, len(blob)) == 1
        c.save()
        return c

    def alarm(self, now_ms, score=0.9, mode=AUTO):
        ev = Event()
        r = self.so.ctrl_alarm(ctypes.byref(self.C), mode, now_ms, score, ctypes.byref(ev))
        self.save()
        return r, ev

    def service(self, now_ms, pump_on):
        ev = Event()
        r = self.so.ctrl_service(ctypes.byref(self.C), now_ms, int(pump_on), ctypes.byref(ev))
        self.save()
        return ev if r else None

    def abort(self, now_ms, why):
        ev = Event()
        r = self.so.ctrl_abort(ctypes.byref(self.C), now_ms, why, ctypes.byref(ev))
        self.save()
        return ev if r else None

    def arms(self):
        return list(self.C.s.arm_pct[:self.C.s.n_arms])


def block_order(seed, block, n, so=None):
    """The C function ctrl_block_order, for checking control/design.py against it."""
    so = so or lib()
    out = (u8 * n)()
    so.ctrl_block_order(seed, block, n, out)
    return list(out)
