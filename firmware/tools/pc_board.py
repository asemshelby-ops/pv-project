"""Runs the real logger program on the PC: firmware/logger/logger.ino with every pv_*_logic.c and
pv_pump.cpp, on a fake board (firmware/tools/pc_board: clock, sensors, pump, card, flash store).

    from pc_board import build, Board
    exe = build(folder, "-DENABLE_PUMP=1", "-DHAS_FLOW=1")
    b = Board(exe, another_folder)
    log = b.power_on("type CTRL AUTO", "set alarm 1", "run 60000")   # ends with the power lost
    log = b.power_on("run 60000")                                    # the next boot: same flash

By hand, one start with a new card and flash; the files stay in out/pc_board/ to look at:
    python firmware/tools/pc_board.py "run 60000"
    python firmware/tools/pc_board.py -DENABLE_PUMP=1 "run 1000" "type PUMP RESET" "type CTRL MANUAL" "type PUMP 60" "run 5000"
Commands: "run <ms>", "type <text>", "set <name> <value>" (names: Board::set() in pc_board/board.h).

It checks the program's logic, above all what survives a reset. It is not the board: no timing,
no electrical behaviour, and the pump current is a number the test chooses.
"""
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
FAKE = ROOT / "firmware/tools/pc_board"
SRC = ROOT / "firmware/libraries/PvDaq/src"
REAL = ["PvDaq.h", "pv_config.h", "pv_device.h", "pv_status.h", "pv_wifi.h", "pv_pump.h", "pv_pump.cpp"]
FAKED = {"drivers.h": ["pv_ds3231.h", "pv_bme280.h", "pv_pahub.h", "pv_ina226.h", "pv_ds18b20.h",
                       "pv_pyr20.h", "pv_sdcard.h", "pv_flashring.h", "pv_flow.h"],
         "esp.h": ["driver/gpio.h", "esp_system.h", "esp_task_wdt.h"]}


def find_gxx():
    return shutil.which("g++")


def build(folder, *defines, sketch=None, src=None):
    """Compiles the logger for the PC with these -D switches; returns the program's path.
    `sketch` / `src`: another logger.ino / library folder, to try a version that is not in the tree."""
    folder, src = pathlib.Path(folder), pathlib.Path(src or SRC)
    folder.mkdir(parents=True, exist_ok=True)
    for f in [src / n for n in REAL] + sorted(src.glob("pv_*_logic.[ch]")) + sorted(FAKE.iterdir()):
        shutil.copy(f, folder)
    text = pathlib.Path(sketch or ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8")
    (folder / "logger.ino").write_text(with_prototypes(text), encoding="utf-8")
    for fake, names in FAKED.items():
        for n in names:
            (folder / n).parent.mkdir(exist_ok=True)
            (folder / n).write_text(f'#pragma once\n#include "{fake}"\n')
    inc = [f"-I{folder}", f"-I{ROOT / 'export/c'}", f"-I{ROOT / 'export/c/generated'}"]
    objects = []
    for c in sorted(folder.glob("pv_*_logic.c")):
        objects.append(str(c.with_suffix(".o")))
        run([find_gxx().replace("g++", "gcc"), "-std=c99", "-O1", *defines, *inc, "-c", str(c), "-o",
             objects[-1]])
    windows = sys.platform == "win32"      # there static: Git Bash finds another libstdc++-6.dll first
    exe = folder / ("logger.exe" if windows else "logger")
    run([find_gxx(), "-std=c++17", "-O1", *(["-static"] if windows else []), *defines, *inc,
         str(folder / "main.cpp"), str(folder / "pv_pump.cpp"), *objects, "-o", str(exe)])
    return exe


def with_prototypes(text):
    """What the Arduino builder does to a sketch: every function declared before the first one."""
    found = list(re.finditer(r"^(?:void|bool|int|float|uint32_t|const char \*)\s*\w+\([^;{]*\) \{", text, re.M))
    first = found[0].start()
    line = text.count("\n", 0, first) + 1
    return (text[:first] + " ".join(m[0][:-2] + ";" for m in found)
            + f"\n#line {line}\n" + text[first:])


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stdout}{r.stderr}")


class Log(list):
    """[(ms, "@" or "|", text), ...] of one power-on."""

    def board(self, text):
        return [ms for ms, who, t in self if who == "@" and t == text]

    def said(self, text):
        return [t for _, who, t in self if who == "|" and text in t]


class Board:
    def __init__(self, exe, folder):
        self.exe, self.folder = exe, pathlib.Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def power_on(self, *commands):
        r = subprocess.run([str(self.exe), str(self.folder)], input="\n".join(commands) + "\n",
                           capture_output=True, text=True, timeout=300)
        if r.returncode:
            raise RuntimeError(f"exit {r.returncode}: {r.stderr or r.stdout[-2000:]}")
        log = Log()
        for line in r.stdout.splitlines():
            ms, who, text = line.split(" ", 2)
            log.append((int(ms), who, text))
        return log

    def nvs(self, key):
        """The bytes stored under this key, None if there is none."""
        p = self.folder / "nvs" / key
        return p.read_bytes() if p.exists() else None


def main(args):
    defines = [a for a in args if a.startswith("-D")]
    commands = [a for a in args if not a.startswith("-D")] or ["run 60000"]
    if not find_gxx():
        sys.exit("no g++ on this computer: the logger can't run on the PC here")
    out = ROOT / "out/pc_board"
    shutil.rmtree(out, ignore_errors=True)
    for ms, who, text in Board(build(out / "build", *defines), out / "board").power_on(*commands):
        print(ms, who, text)
    print(f"card and flash of this run: {out / 'board'}")


if __name__ == "__main__":
    main(sys.argv[1:])
